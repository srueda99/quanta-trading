import os
import sys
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
# Importa los scripts del bot
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
from src.Crypto.core.market_analyzer import MarketAnalyzer
from src.Crypto.strategies.base_strategy import BaseStrategy
from src.Crypto.strategies.bollinger import BollingerReversion
from src.Crypto.strategies.momentum_breakout import MomentumBreakout

class QuantaDataMiner:
    def __init__(self, config_path="config.json"):
        # Valores de extracción
        self.config = self.load_config(config_path)
        self.symbols = self.config['trading']['symbols']
        self.timeframe = self.config['trading']['timeframe']
        self.ema_window = self.config['strategy_parameters']['ema_trend']['window']
        self.slope_lookback = self.config['strategy_parameters']['ema_trend']['slope_lookback']
        self.atr_window = self.config['strategy_parameters']['atr_filter']['window']
        self.vol_window = self.config['strategy_parameters']['regime']['vol_window']
        self.rsi_window = self.config['strategy_parameters']['rsi']['window']
        self.adx_window = self.config['strategy_parameters']['adx']['window']
        # Instancia las Estrategias
        self.analyzer = MarketAnalyzer(self.config)
        p_mom = self.config['strategy_parameters']['momentum_pullback']
        p_boll = self.config['strategy_parameters']['bollinger_reversion']
        self.momentum_strats = {
            sym: MomentumBreakout(symbol=sym,
                                lookback=p_mom['lookback'],
                                rsi_max=p_mom['rsi_max'],
                                rsi_min=p_mom['rsi_min'],
                                atr_window=self.atr_window,
                                market_weight=p_mom['market_weight'],
                                pullback_weight=p_mom['pullback_weight'],
                                rsi_weight=p_mom['rsi_weight'])
            for sym in self.symbols
        }
        self.bollinger_strats = {
            sym: BollingerReversion(symbol=sym,
                                    window=p_boll['window'],
                                    std_dev=p_boll['std_dev'],
                                    rsi_oversold=p_boll['rsi_oversold'],
                                    rsi_overbought=p_boll['rsi_overbought'])
            for sym in self.symbols
        }
        # Umbrales para operar
        self.momentum_threshold = self.config['strategy_parameters']['thresholds']['momentum_breakout']
        self.bollinger_threshold = self.config['strategy_parameters']['thresholds']['bollinger_reversion']
        self.min_conviction = self.config['trading']['min_conviction_to_trade']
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
        self.metadata_obj = MetaData()
        self.market_metrics_table = Table('market_metrics', self.metadata_obj, autoload_with=self.engine)
        self.max_workers = self.config.get('mining', {}).get('max_workers', 5)

    # FUNCTION - Carga el archivo de configuración
    def load_config(self, path):
        if os.path.exists(path):
            with open(path, 'r') as f:
                return json.load(f)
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
                    macro_dist_pct DOUBLE PRECISION,
                    open_interest DOUBLE PRECISION,
                    funding_rate DOUBLE PRECISION,
                    rsi_lag_1 DOUBLE PRECISION, rsi_lag_2 DOUBLE PRECISION, rsi_lag_3 DOUBLE PRECISION, rsi_velocity DOUBLE PRECISION,
                    rvol_lag_1 DOUBLE PRECISION, rvol_lag_2 DOUBLE PRECISION, rvol_lag_3 DOUBLE PRECISION, rvol_velocity DOUBLE PRECISION,
                    adx_lag_1 DOUBLE PRECISION, adx_lag_2 DOUBLE PRECISION, adx_lag_3 DOUBLE PRECISION, adx_velocity DOUBLE PRECISION,
                    ema_slope_lag_1 DOUBLE PRECISION, ema_slope_lag_2 DOUBLE PRECISION, ema_slope_lag_3 DOUBLE PRECISION, ema_slope_velocity DOUBLE PRECISION,
                    regime_detected VARCHAR(50),
                    market_score INTEGER DEFAULT 0,
                    bot_direction INTEGER DEFAULT 0,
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
        with self.engine.connect() as conn:
            result = conn.execute(
                text("""
                    SELECT COUNT(*), MAX(timestamp) 
                    FROM market_metrics 
                    WHERE symbol = :sym 
                      AND snapshot_id = 'QUANTATRAIN3' 
                      AND timestamp >= :cutoff
                """),
                {"sym": clean_symbol, "cutoff": cutoff}
            )
            row = result.fetchone()
            current_count = row[0] if row else 0
            max_ts = row[1] if row else None
            if current_count > 0 and max_ts:
                if isinstance(max_ts, str):
                    max_ts = datetime.fromisoformat(max_ts.replace('Z', '+00:00'))
                elif isinstance(max_ts, datetime) and max_ts.tzinfo is None:
                    max_ts = max_ts.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - max_ts < timedelta(hours=4):
                    return current_count
            return 0

    # FUNCTION - Hace un query a la base de datos
    def _load_from_db(self, symbol, days_back):
        clean_symbol = symbol.replace("/USDT:USDT", "")
        cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
        query = text("""
            SELECT *
            FROM market_metrics 
            WHERE symbol = :sym 
              AND snapshot_id = 'QUANTATRAIN3' 
              AND timestamp >= :cutoff 
            ORDER BY timestamp
        """)
        return pd.read_sql(query, self.engine, params={"sym": clean_symbol, "cutoff": cutoff})

    # FUNCTION - Guarda los datos segmentados por lotes
    def _save_to_db(self, df, chunk_size=5000):
        if df.empty:
            return
        rows = df.to_dict('records')
        for i in range(0, len(rows), chunk_size):
            batch = rows[i:i + chunk_size]
            with self.engine.begin() as conn:
                stmt = pg_insert(self.market_metrics_table).values(batch)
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
                print(f"⚠️  [{symbol}] Error OHLCV: {e}. Reintentando en {backoff_sec + jitter:.2f}s...")
                time.sleep(backoff_sec + jitter)
                backoff_sec = min(backoff_sec * 2.0, 60.0)
        if not all_candles:
            return None
        df = pd.DataFrame(all_candles, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
        df.drop_duplicates(subset=['timestamp'], inplace=True)
        df.sort_values('timestamp', inplace=True)
        df.reset_index(drop=True, inplace=True)
        return df

    # FUNCTION - Descarga el historial de funding rates
    def _fetch_funding_history(self, exchange, symbol, days_back):
        since = exchange.milliseconds() - (days_back * 24 * 60 * 60 * 1000)
        all_funding = []
        while since < exchange.milliseconds():
            try:
                rates = exchange.fetch_funding_rate_history(symbol, since=since, limit=200)
                if not rates: break
                all_funding.extend(rates)
                since = rates[-1]['timestamp'] + 1
                time.sleep(exchange.rateLimit / 1000)
            except Exception:
                time.sleep(2)
                break
        if not all_funding: return pd.DataFrame(columns=['timestamp', 'funding_rate'])
        df = pd.DataFrame([{'timestamp': f['timestamp'], 'funding_rate': f['fundingRate']} for f in all_funding])
        df.drop_duplicates(subset=['timestamp'], inplace=True)
        return df.sort_values('timestamp')

    # FUNCTION - Descarga el historial de open interest
    def _fetch_open_interest_history(self, exchange, symbol, days_back):
        since = exchange.milliseconds() - (days_back * 24 * 60 * 60 * 1000)
        all_oi = []
        while since < exchange.milliseconds():
            try:
                oi_records = exchange.fetch_open_interest_history(symbol, timeframe=self.timeframe, since=since, limit=500)
                if not oi_records: break
                all_oi.extend(oi_records)
                since = oi_records[-1]['timestamp'] + 1
                time.sleep(exchange.rateLimit / 1000)
            except Exception:
                try:
                    market = exchange.market(symbol)
                    native_interval = '15min' if self.timeframe == '15m' else self.timeframe
                    res = exchange.publicGetV5MarketOpenInterest({
                        'category': 'linear', 'symbol': market['id'],
                        'intervalTime': native_interval, 'startTime': since, 'limit': 500
                    })
                    list_oi = res.get('result', {}).get('list', [])
                    if not list_oi: break
                    records = [{'timestamp': int(item['timestamp']), 'open_interest': float(item['openInterest'])} for item in list_oi]
                    all_oi.extend(records)
                    since = sorted(records, key=lambda x: x['timestamp'])[-1]['timestamp'] + 1
                    time.sleep(exchange.rateLimit / 1000)
                except:
                    time.sleep(2)
                    break
        if not all_oi: return pd.DataFrame(columns=['timestamp', 'open_interest'])
        parsed = []
        for item in all_oi:
            if isinstance(item, dict):
                ts = item.get('timestamp')
                oi_val = item.get('openInterest') or item.get('open_interest') or item.get('info', {}).get('openInterest')
                if ts is not None and oi_val is not None:
                    parsed.append({'timestamp': int(ts), 'open_interest': float(oi_val)})
        df = pd.DataFrame(parsed, columns=['timestamp', 'open_interest'])
        if not df.empty:
            df.drop_duplicates(subset=['timestamp'], inplace=True)
            df.sort_values('timestamp', inplace=True)
            df['open_interest'] = df['open_interest'].pct_change().fillna(0)
        return df

    # FUNCTION - Calcula las métricas simulando el bot en vivo
    def compute_metrics(self, df, symbol):
        window_size = self.ema_window + 50 
        if df is None or df.empty or len(df) < window_size:
            return None
        df['ema_macro_val'] = df['close'].ewm(span=self.ema_window, adjust=False).mean()
        df['macro_dist_pct'] = ((df['close'] - df['ema_macro_val']) / df['ema_macro_val']) * 100
        df_len = len(df)
        results = []
        # Simula el comportamiento del mercado pasando cada vela
        mom_strat = self.momentum_strats[symbol]
        boll_strat = self.bollinger_strats[symbol]
        for i in range(window_size, df_len):
            live_view = df.iloc[i - window_size : i + 1]
            # Pasa el DataFrame al Analyzer para ser clasificado
            market_data = self.analyzer.evaluate_market(live_view)
            regime = market_data.get('regime', 'SKIP')
            direction = market_data.get('allowed_direction')
            pre_score = market_data.get('score')
            total_score = 0
            # Pasa los datos a las estrategias
            if regime != "SKIP":
                rsi_val = market_data.get('rsi')
                atr_val = market_data.get('atr')
                if regime == "MOMENTUM":
                    signal_data = mom_strat.generate_signal(live_view, direction, pre_score, rsi_val, atr_val)
                    total_score = signal_data['signal'] * signal_data['conviction']
                elif regime == "BOLLINGER":
                    signal_data = boll_strat.generate_signal(live_view, direction, pre_score, rsi_val)
                    total_score = signal_data['signal'] * signal_data['conviction']
            else:
                pre_score = 0
            current_row = df.iloc[i]
            direction_int = 1 if direction == "LONG" else (-1 if direction == "SHORT" else 0)
            results.append({
                'timestamp': current_row['timestamp'],
                'high': current_row['high'],
                'low': current_row['low'],
                'open_interest': current_row.get('open_interest', 0.0),
                'funding_rate': current_row.get('funding_rate', 0.0),
                'close_price': current_row['close'],
                'rsi': market_data.get('rsi', np.nan),
                'rvol': market_data.get('rvol', np.nan),
                'adx': market_data.get('adx', np.nan),
                'atr': market_data.get('atr_pct', np.nan),
                'atr_avg': market_data.get('atr_avg_pct', np.nan),
                'ema_slope': market_data.get('ema_slope', np.nan),
                'macro_dist_pct': current_row['macro_dist_pct'],
                'regime_detected': regime,
                'pre_market_score': pre_score,
                'market_score': total_score,
                'bot_direction': direction_int,
            })
        final_df = pd.DataFrame(results)
        if final_df.empty:
            return None
        # Calcula Lags para XGBoost
        features_to_lag = ['rsi', 'rvol', 'adx', 'ema_slope']
        for col in features_to_lag:
            final_df[f'{col}_lag_1'] = final_df[col].shift(1)
            final_df[f'{col}_lag_2'] = final_df[col].shift(2)
            final_df[f'{col}_lag_3'] = final_df[col].shift(3)
            final_df[f'{col}_velocity'] = final_df[col] - final_df[f'{col}_lag_1']
        # Columnas adicionales para el etiquetado
        final_df['snapshot_id'] = 'QUANTATRAIN3'
        final_df['timestamp'] = pd.to_datetime(final_df['timestamp'], unit='ms', utc=True)
        final_df['day_week'] = final_df['timestamp'].dt.dayofweek
        return final_df

    # FUNCTION - Etiqueta los datos para el entrenamiento
    def labeling(self, df, forward_candles=8, atr_multiplier=1.5):
        if df is None or df.empty:
            return None
        total_rows = len(df)
        results = np.full(total_rows, np.nan, dtype=float)
        forward_returns = np.zeros(total_rows, dtype=float)
        close_prices = df['close_price'].values
        high_prices = df['high'].values
        low_prices = df['low'].values
        atr_values = df['atr'].values
        for idx in range(total_rows):
            current_atr = atr_values[idx] 
            distance = current_atr * atr_multiplier 
            end_idx = min(idx + int(forward_candles) + 1, total_rows)
            entry_price = close_prices[idx]
            upper_barrier = entry_price * (1 + distance)
            lower_barrier = entry_price * (1 - distance)
            label = np.nan
            final_return = 0.0
            both_hit = False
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
                # Verifica si el precio rompió en ambas direcciones
                elif current_high >= upper_barrier and current_low <= lower_barrier:
                    final_return = ((current_close - entry_price) / entry_price) * 100
                    both_hit = True
                    break
            # Si no rompió en ninguna dirección
            if pd.isna(label) and end_idx > idx + 1 and not both_hit:
                last_available_close = close_prices[end_idx - 1]
                final_return = ((last_available_close - entry_price) / entry_price) * 100
            results[idx] = label
            forward_returns[idx] = final_return
        # Asigna los valores a las columnas
        df['result'] = results
        df['forward_return_pct'] = forward_returns
        # Elimina las últimas filas correspondientes a las velas futuras
        df = df.iloc[:-forward_candles].copy()
        # Elimina los nulos de la columna result
        print(f"Total de registros antes del etiquetado: {len(df)}")
        df = df.dropna(subset=['result']).copy()
        print(f"Total de registros después del etiquetado: {len(df)}")
        # Convierte la columna result a entero
        df['result'] = df['result'].astype(int)
        return df

    # FUNCTION - Procesa cada símbolo
    def process_symbol(self, symbol, days_back, forward_candles, atr_multiplier):
        clean_symbol = symbol.replace("/USDT:USDT", "")
        print(f"⏳  Procesando {clean_symbol}...")
        # Verifica si hay datos en caché
        count = self._cache_count(symbol, days_back)
        if count > 0:
            print(f"🗂️ [CACHED] {symbol} cargado desde base de datos ({count} registros).")
            return clean_symbol, self._load_from_db(symbol, days_back), None
        # Descarga los datos desde Bybit
        raw_df = self._fetch_ohlcv(symbol, days_back)
        if raw_df is None or raw_df.empty:
            return clean_symbol, None, "Sin datos OHLCV"
        # Descarga los datos de derivados desde Bybit
        exchange = ccxt.bybit({'enableRateLimit': True, 'options': {'defaultType': 'linear'}})
        funding_df = self._fetch_funding_history(exchange, symbol, days_back)
        oi_df = self._fetch_open_interest_history(exchange, symbol, days_back)
        # Fusión dinámica asincrónica
        raw_df.sort_values('timestamp', inplace=True)
        if not funding_df.empty:
            raw_df = pd.merge_asof(raw_df, funding_df, on='timestamp', direction='backward')
        else:
            raw_df['funding_rate'] = 0.0
        if not oi_df.empty:
            raw_df = pd.merge_asof(raw_df, oi_df, on='timestamp', direction='backward')
        else: raw_df['open_interest'] = 0.0
        # Rellenar cualquier NaNs temporal en derivados
        raw_df['funding_rate'] = raw_df['funding_rate'].ffill().fillna(0.0)
        raw_df['open_interest'] = raw_df['open_interest'].ffill().fillna(0.0)
        # Cálculo de Indicadores, Filtros y Lags
        features_df = self.compute_metrics(raw_df, symbol)
        if features_df is None: return clean_symbol, None, f"Datos insuficientes (< {self.ema_window} velas)"
        # Etiquetado
        labeled_df = self.labeling(features_df, forward_candles, atr_multiplier)
        if labeled_df is None or labeled_df.empty:
            return clean_symbol, None, "Sin etiquetas válidas"
        # Filtrado de datos sin dirección
        print(f"Total de registros antes del filtrado: {len(labeled_df)}")
        mask = (labeled_df['pre_market_score'] != 0) & (labeled_df['market_score'].abs() >= self.min_conviction)
        final_df = labeled_df[mask].copy()
        if final_df.empty: return clean_symbol, None, "Sin datos después del filtrado"
        print(f"Total de registros después del filtrado: {len(final_df)}")
        final_df['symbol'] = clean_symbol
        output_cols = [
            'timestamp', 'snapshot_id', 'symbol', 'day_week', 'close_price', 
            'rsi', 'rvol', 'adx', 'atr', 'atr_avg', 'ema_slope',
            'macro_dist_pct', 'open_interest', 'funding_rate',
            'rsi_lag_1', 'rsi_lag_2', 'rsi_lag_3', 'rsi_velocity',
            'rvol_lag_1', 'rvol_lag_2', 'rvol_lag_3', 'rvol_velocity',
            'adx_lag_1', 'adx_lag_2', 'adx_lag_3', 'adx_velocity',
            'ema_slope_lag_1', 'ema_slope_lag_2', 'ema_slope_lag_3', 'ema_slope_velocity',
            'regime_detected', 'market_score', 'bot_direction', 'result', 'forward_return_pct'
        ]
        result_df = final_df[output_cols].copy()
        self._save_to_db(result_df)
        return clean_symbol, result_df, None

    # FUNCTION - Inicia el proceso de minado
    def start_mining(self, days_back=30, forward_candles=4, atr_multiplier=1.5):
        start_time = time.time()
        print(f"⛏️  INICIANDO MINADO")
        print(f"   Símbolos: {len(self.symbols)} | Ventana Histórica: {days_back} días | Workers: {self.max_workers}")
        print(f"==================================================")
        dataset = {}
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {executor.submit(self.process_symbol, symbol, days_back, forward_candles, atr_multiplier): symbol for symbol in self.symbols}
            for future in as_completed(futures):
                symbol = futures[future]
                clean_symbol, df, error = future.result()
                if error:
                    print(f"❌  {symbol}: Falla en el pipeline -> {error}")
                    continue
                dataset[clean_symbol] = df
                print(f"✅  {clean_symbol} Sincronizado en Postgres.")
        print(f"==================================================")
        print(f"🏁  MINADO TERMINADO EN {time.time() - start_time:.2f} SEGUNDOS.")
        return dataset

if __name__ == "__main__":
    miner = QuantaDataMiner()
    dataset = miner.start_mining(days_back=730, forward_candles=16, atr_multiplier=1.5)