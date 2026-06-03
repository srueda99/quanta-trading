import os
import json
import time
import random
import ccxt
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from sqlalchemy import create_engine, MetaData, Table, text
from sqlalchemy.dialects.postgresql import insert as pg_insert


class QuantaDataMiner:
    def __init__(self, config_path="config.json"):
        # Valores de extracción
        self.config = self.load_config(config_path)
        self.symbols = self.config['trading']['symbols']
        self.timeframe = self.config['trading']['timeframe']
        self.ema_window = 200
        self.slope_lookback = 5
        self.atr_window = 14
        self.vol_window = 20
        self.rsi_window = 14
        self.adx_window = 14
        # Valores de conexión a la base de datos
        db = self.config.get('database', {})
        self.db_url = (
            f"postgresql://{db.get('user', 'postgres')}:{db.get('password', 'postgres')}"
            f"@{db.get('host', 'localhost')}:{db.get('port', 5432)}"
        )
        # Pool de conexiones
        self.engine = create_engine(
            self.db_url, 
            pool_size=10, 
            max_overflow=20, 
            pool_pre_ping=True
        )
        self.init_db()
        self.max_workers = self.config.get('mining', {}).get('max_workers', 5)

    # FUNCTION - Carga el archivo de configuración
    def load_config(self, path):
        if os.path.exists(path):
            with open(path, 'r') as f:
                return json.load(f)
        else:
            print("No existe el archivo de configuración")
            return None

    # FUNCTION - Inicializa la base de datos
    def init_db(self):
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS market_metrics (
                    timestamp TIMESTAMPTZ NOT NULL,
                    snapshot_id VARCHAR(50) NOT NULL,
                    symbol VARCHAR(20) NOT NULL,
                    day_week INTEGER,
                    close_price DOUBLE PRECISION,
                    rsi DOUBLE PRECISION,
                    rvol DOUBLE PRECISION,
                    adx DOUBLE PRECISION,
                    atr DOUBLE PRECISION,
                    atr_avg DOUBLE PRECISION,
                    ema_slope DOUBLE PRECISION,
                    regime_detected VARCHAR(50),
                    market_score INTEGER DEFAULT 0,
                    result INTEGER DEFAULT 0,
                    forward_return_pct DOUBLE PRECISION,
                    PRIMARY KEY (symbol, timestamp) 
                )
            """))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_metrics_snapshot ON market_metrics(snapshot_id);"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_metrics_regime_result ON market_metrics(regime_detected, result);"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_metrics_time_brin ON market_metrics USING BRIN (timestamp);"))

    # FUNCTION - Verifica si hay datos en caché
    def _cache_count(self, symbol, days_back):
        clean_symbol = symbol.replace("/USDT:USDT", "")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
        # Calcula la cantidad de velas que deberian existir con un margen de error del 5%
        expected_candles = 0
        if days_back <= 5:
            expected_candles = int(((days_back * 24 * 60) / 15) - 24) * 0.95
        else:
            expected_candles = int((days_back * 24 * 60) / 15) * 0.95
        # Trae todos los datos que tenga el simbolo desde los dias indicados
        with self.engine.connect() as conn:
            result = conn.execute(
                text("SELECT COUNT(*) FROM market_metrics WHERE symbol = :sym AND timestamp >= :cutoff"),
                {"sym": clean_symbol, "cutoff": cutoff}
            )
            current_count = result.scalar()
            return current_count if current_count >= expected_candles else 0

    # FUNCTION - Hace un query a la base de datos
    def _load_from_db(self, symbol, days_back):
        clean_symbol = symbol.replace("/USDT:USDT", "")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
        query = text("SELECT * FROM market_metrics WHERE symbol = :sym AND timestamp >= :cutoff ORDER BY timestamp")
        return pd.read_sql(query, self.engine, params={"sym": clean_symbol, "cutoff": cutoff})

    # FUNCTION - Guarda los datos segmentados por lotes
    def _save_to_db(self, df, chunk_size=5000):
        if df.empty:
            return
        metadata = MetaData()
        market_metrics = Table('market_metrics', metadata, autoload_with=self.engine)
        rows = df.to_dict('records')
        # Lotes de 5000 máximo para evitar desbordamiento
        for i in range(0, len(rows), chunk_size):
            batch = rows[i:i + chunk_size]
            with self.engine.begin() as conn:
                stmt = pg_insert(market_metrics).values(batch)
                update_cols = {c: stmt.excluded[c] for c in df.columns if c not in ('timestamp', 'symbol')}
                stmt = stmt.on_conflict_do_update(
                    index_elements=['timestamp', 'symbol'],
                    set_=update_cols
                )
                conn.execute(stmt)

    # FUNCTION - Descarga los datos desde Bybit
    def _fetch_ohlcv(self, symbol, days_back):
        exchange = ccxt.bybit({'enableRateLimit': True, 'options': {'defaultType': 'linear'}})
        since = exchange.milliseconds() - (days_back * 24 * 60 * 60 * 1000)
        all_candles = []
        limit = 1000
        # Reintentos para sortear los Rate Limits
        backoff_sec = 2.0 
        while since < exchange.milliseconds():
            try:
                candles = exchange.fetch_ohlcv(symbol, timeframe=self.timeframe, since=since, limit=limit)
                if not candles:
                    break
                all_candles.extend(candles)
                since = candles[-1][0] + 1
                backoff_sec = max(2.0, backoff_sec * 0.5)
                time.sleep((exchange.rateLimit / 1000) + random.uniform(0.1, 0.4))
            except Exception as e:
                jitter = random.uniform(0.5, 1.5)
                print(f"⚠️  [{symbol}] Error de tasa de solicitudes/red: {e}. Reintentando en {backoff_sec + jitter:.2f}s...")
                time.sleep(backoff_sec + jitter)
                backoff_sec = min(backoff_sec * 2.0, 60.0)
        if not all_candles:
            return None
        df = pd.DataFrame(all_candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df.drop_duplicates(subset=['timestamp'], inplace=True)
        df.sort_values('timestamp', inplace=True)
        df.reset_index(drop=True, inplace=True)
        return df

    # FUNCTION - Calcula las métricas
    def compute_metrics(self, df):
        if df is None or df.empty or len(df) < 50:
            return None
        df.rename(columns={'close': 'close_price'}, inplace=True)
        # ATR
        prev_close = df['close_price'].shift(1)
        tr1 = df['high'] - df['low']
        tr2 = (df['high'] - prev_close).abs()
        tr3 = (df['low'] - prev_close).abs()
        tr = pd.DataFrame({'tr1': tr1, 'tr2': tr2, 'tr3': tr3}).max(axis=1)
        df['atr'] = tr.ewm(alpha=1/self.atr_window, adjust=False).mean()
        df['atr_avg'] = df['atr'].rolling(window=self.vol_window).mean()
        df['atr_pct'] = df['atr'] / df['close_price']
        df['atr_avg_pct'] = df['atr_avg'] / df['close_price']
        df['atr'] = df['atr_pct']
        df['atr_avg'] = df['atr_avg_pct']
        # RVOL
        vol_avg = df['volume'].rolling(window=self.vol_window).mean()
        df['rvol'] = np.where(vol_avg == 0, 0, df['volume'] / vol_avg)
        # RSI
        delta = df['close_price'].diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        ema_gain = gain.ewm(alpha=1/self.rsi_window, adjust=False).mean()
        ema_loss = loss.ewm(alpha=1/self.rsi_window, adjust=False).mean()
        rs = ema_gain / (ema_loss + 1e-10)
        df['rsi'] = 100 - (100 / (1 + rs))
        # ADX
        up_move = df['high'] - df['high'].shift(1)
        down_move = df['low'].shift(1) - df['low']
        plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=df.index)
        minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=df.index)
        tr_rma = tr.ewm(alpha=1/self.adx_window, adjust=False).mean()
        plus_dm_rma = plus_dm.ewm(alpha=1/self.adx_window, adjust=False).mean()
        minus_dm_rma = minus_dm.ewm(alpha=1/self.adx_window, adjust=False).mean()
        plus_di = 100 * (plus_dm_rma / tr_rma)
        minus_di = 100 * (minus_dm_rma / tr_rma)
        dx = (abs(plus_di - minus_di) / (plus_di + minus_di + 1e-10)) * 100
        df['adx'] = dx.ewm(alpha=1/self.adx_window, adjust=False).mean()
        # EMA Slope
        ema_macro = df['close_price'].ewm(span=self.ema_window, adjust=False).mean()
        df['ema_slope'] = ema_macro.pct_change(periods=self.slope_lookback)
        # Asigna los valores al Dataset
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms', utc=True)
        df['day_week'] = df['timestamp'].dt.dayofweek
        df['snapshot_id'] = 'DANDINGDONG1'
        df['regime_detected'] = 'HISTORICAL_DATA'
        df['market_score'] = 0
        subset = ['rsi', 'rvol', 'adx', 'atr_avg_pct', 'ema_slope']
        df = df.dropna(subset=subset).copy()
        return df

    # FUNCTION - Etiqueta los datos para el entrenamiento
    def labeling(self, df, forward_candles=8, atr_multiplier=1.5):
        if df is None or df.empty:
            return None
        total_rows = len(df)
        results = np.zeros(total_rows, dtype=int)
        forward_returns = np.zeros(total_rows, dtype=float)
        # Extrae los valores del dataframe
        close_prices = df['close_price'].values
        high_prices = df['high'].values
        low_prices = df['low'].values
        atr_values = df['atr'].values
        # Se itera en el rango del tamaño de la ventana
        for idx in range(total_rows):
            # Se calcula el umbral dinámico basado en ATR
            current_atr = atr_values[idx] 
            distance = current_atr * atr_multiplier 
            end_idx = min(idx + float(forward_candles) + 1, total_rows)
            end_idx = int(end_idx)
            entry_price = close_prices[idx]
            upper_barrier = entry_price * (1 + distance)
            lower_barrier = entry_price * (1 - distance)
            label = 0
            final_return = 0.0
            # Analiza la trayectoria vela por vela
            for future_idx in range(idx + 1, end_idx):
                current_high = high_prices[future_idx]
                current_low = low_prices[future_idx]
                current_close = close_prices[future_idx]
                # Verifica si el precio rompió al alza
                if current_high >= upper_barrier and current_low > lower_barrier:
                    label = 1
                    final_return = ((upper_barrier - entry_price) / entry_price) * 100
                    break
                # Verifica si el precio rompió a la baja
                elif current_low <= lower_barrier and current_high < upper_barrier:
                    label = -1
                    final_return = ((lower_barrier - entry_price) / entry_price) * 100
                    break
                # Si el precio rompió ambas barreras en la misma vela
                elif current_high >= upper_barrier and current_low <= lower_barrier:
                    label = 0
                    final_return = ((current_close - entry_price) / entry_price) * 100
                    break
            # Si sale del bucle por tiempo
            if label == 0 and end_idx > idx + 1:
                last_available_close = close_prices[end_idx - 1]
                final_return = ((last_available_close - entry_price) / entry_price) * 100
            # Asigna los valores a las columnas
            results[idx] = label
            forward_returns[idx] = final_return
        df['result'] = results
        df['forward_return_pct'] = forward_returns
        # Elimina las últimas N velas del final del dataset porque están incompletas
        return df.iloc[:-forward_candles].copy()

    # FUNCTION - Procesa cada símbolo
    def process_symbol(self, symbol, days_back, forward_candles, atr_multiplier):
        clean_symbol = symbol.replace("/USDT:USDT", "")
        # Busca si hay datos recientes en la base de datos
        count = self._cache_count(symbol, days_back)
        if count > 0:
            print(f"📦 [CACHE] {symbol} cargado desde base de datos ({count} registros).")
            return clean_symbol, self._load_from_db(symbol, days_back), None
        # Descarga los datos desde Bybit
        raw_df = self._fetch_ohlcv(symbol, days_back)
        if raw_df is None:
            return clean_symbol, None, "Sin datos desde el exchange"
        # Calcula las métricas
        features_df = self.compute_metrics(raw_df)
        if features_df is None:
            return clean_symbol, None, "Datos insuficientes (< 50 velas)"
        # Etiqueta los datos
        final_df = self.labeling(features_df, forward_candles, atr_multiplier)
        if final_df is None or final_df.empty:
            return clean_symbol, None, "Sin etiquetas válidas"
        final_df['symbol'] = clean_symbol
        output_cols = [
            'timestamp', 'snapshot_id', 'symbol', 'day_week',
            'close_price', 'rsi', 'rvol', 'adx', 'atr',
            'atr_avg', 'ema_slope', 'regime_detected',
            'market_score', 'result', 'forward_return_pct'
        ]
        result_df = final_df[output_cols].copy()
        # Guarda en base de datos local de forma asíncrona por hilos
        self._save_to_db(result_df)
        return clean_symbol, result_df, None

    # FUNCTION - Inicia el proceso de minado
    def start_mining(self, days_back=30, forward_candles=4, atr_multiplier=1.5):
        start_time = time.time()
        print(f"⛏️  INICIANDO MINADO DE DATOS HISTÓRICOS ASÍNCRONO")
        print(f"   Símbolos: {len(self.symbols)} | Ventana Histórica: {days_back} días | Workers: {self.max_workers}")
        print(f"==================================================")
        # Inicia los workers
        dataset = {}
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(self.process_symbol, symbol, days_back, forward_candles, atr_multiplier): symbol
                for symbol in self.symbols
            }
            for future in as_completed(futures):
                symbol = futures[future]
                clean_symbol, df, error = future.result()
                if error:
                    print(f"❌  {symbol}: Falla en el pipeline -> {error}")
                    continue
                dataset[clean_symbol] = df
                print(f"✅  {clean_symbol} Procesado exitosamente. Sincronizado en Postgres.")
        end_time = time.time()
        print(f"==================================================")
        print(f"🏁  MINADO TERMINADO EN {end_time - start_time:.2f} SEGUNDOS.")
        return dataset


if __name__ == "__main__":
    miner = QuantaDataMiner()
    # CONFIGURACIÓN
    DAYS_BACK = 365
    FUTURE_CANDLES = 10
    ATR_MULTIPLIER = 1.5
    # INICIO DEL PROCESO
    dataset = miner.start_mining(
        days_back=DAYS_BACK,
        forward_candles=FUTURE_CANDLES,
        atr_multiplier=ATR_MULTIPLIER
    )