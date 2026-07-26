import os
import json
import time
import random
import ccxt
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed
from numpy.lib.stride_tricks import sliding_window_view
from sqlalchemy import create_engine, MetaData, Table, text
from sqlalchemy.dialects.postgresql import insert as pg_insert

SNAPSHOT_ID = "QUANTA_V5"

# Definición de features numéricos
NUMERIC_FEATURES = [
    # Retornos multi-horizonte (en %)
    'ret_1', 'ret_3', 'ret_6', 'ret_12', 'ret_24', 'ret_48', 'ret_96',
    'ret_288', 'ret_672',
    'ret_1_lag_1', 'ret_1_lag_2',
    # Geometría de la vela
    'body_pct', 'upper_wick_pct', 'lower_wick_pct', 'close_pos',
    # Volatilidad
    'atr_pct', 'atr_ratio', 'rv_24', 'vol_ratio_24_96', 'bb_pos', 'bb_width',
    # Tendencia
    'dist_ema_50', 'dist_ema_200', 'ema_50_slope', 'ema_200_slope',
    'rsi', 'rsi_slope', 'adx', 'adx_slope',
    # Estructura de rango (Donchian)
    'donchian_pos_20', 'donchian_pos_96', 'dist_high_96', 'dist_low_96',
    'donchian_pos_672', 'dist_high_672', 'dist_low_672',
    # Volumen
    'rvol_20', 'vol_z_96', 'cvd_24', 'cvd_96',
    # Derivados (funding / open interest)
    'funding_rate', 'funding_z', 'oi_chg_4', 'oi_chg_24', 'oi_chg_96',
    # Contexto cruzado con BTC
    'btc_ret_12', 'btc_ret_96', 'btc_ret_288', 'rel_str_24', 'rel_str_96', 'btc_corr_96',
]

class QuantaDataMiner:
    """
    Controla todo el proceso de ETL de los datos.
    Fase 1: Sincronización de datos crudos (OHLCV + Derivados)
    Fase 2: Cálculo de features numéricos y etiquetado
    Fase 3: Ejecución del minado
    """
    def __init__(self, config_path="config.json"):
        # Valores de extracción
        self.config = self.load_config(config_path)
        self.symbols = self.config['trading']['symbols']
        self.timeframe = self.config['trading']['timeframe']
        self.tf_ms = self._timeframe_ms(self.timeframe)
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
        self.ohlcv_table = Table('ohlcv_raw', self.metadata_obj, autoload_with=self.engine)
        self.features_table = Table('ml_features', self.metadata_obj, autoload_with=self.engine)
        self.max_workers = self.config.get('mining', {}).get('max_workers', 5)

    # FUNCTION - Carga el archivo de configuración
    def load_config(self, path):
        if os.path.exists(path):
            with open(path, 'r') as f:
                return json.load(f)
        return None

    # FUNCTION - Convierte el timeframe a milisegundos
    def _timeframe_ms(self, tf):
        units = {'m': 60_000, 'h': 3_600_000, 'd': 86_400_000}
        return int(tf[:-1]) * units[tf[-1]]

    # FUNCTION - Inicializa las tablas en la base de datos
    def init_db(self):
        feature_ddl = ",\n".join(f"{c} DOUBLE PRECISION" for c in NUMERIC_FEATURES)
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS ohlcv_raw (
                    symbol VARCHAR(20) NOT NULL,
                    timestamp TIMESTAMPTZ NOT NULL,
                    open DOUBLE PRECISION,
                    high DOUBLE PRECISION,
                    low DOUBLE PRECISION,
                    close DOUBLE PRECISION,
                    volume DOUBLE PRECISION,
                    funding_rate DOUBLE PRECISION,
                    open_interest DOUBLE PRECISION,
                    PRIMARY KEY (symbol, timestamp)
                )
            """))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_ohlcv_raw_time ON ohlcv_raw USING BRIN (timestamp);"))
            conn.execute(text(f"""
                CREATE TABLE IF NOT EXISTS ml_features (
                    timestamp TIMESTAMPTZ NOT NULL,
                    snapshot_id VARCHAR(50) NOT NULL,
                    symbol VARCHAR(20) NOT NULL,
                    close_price DOUBLE PRECISION,
                    {feature_ddl},
                    hour INTEGER,
                    day_week INTEGER,
                    result INTEGER,
                    forward_return_pct DOUBLE PRECISION,
                    PRIMARY KEY (symbol, timestamp)
                )
            """))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_ml_features_time ON ml_features USING BRIN (timestamp);"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_ml_features_snapshot ON ml_features(snapshot_id);"))

    # FUNCTION - Upsert genérico por lotes
    def _upsert(self, table, df, chunk_size=10000):
        if df is None or df.empty:
            return
        rows = df.to_dict('records')
        for i in range(0, len(rows), chunk_size):
            batch = rows[i:i + chunk_size]
            with self.engine.begin() as conn:
                stmt = pg_insert(table).values(batch)
                update_cols = {c: stmt.excluded[c] for c in df.columns if c not in ('timestamp', 'symbol')}
                stmt = stmt.on_conflict_do_update(
                    index_elements=['symbol', 'timestamp'],
                    set_=update_cols
                )
                conn.execute(stmt)

    # =========================================
    # FASE 1: SINCRONIZACIÓN DE DATOS CRUDOS.
    # =========================================

    # FUNCTION - Descarga las velas desde el Exchange
    def _fetch_ohlcv(self, exchange, symbol, since_ms):
        all_candles = []
        limit = 1000
        backoff_sec = 2.0
        since = since_ms
        while since < exchange.milliseconds():
            try:
                candles = exchange.fetch_ohlcv(symbol, timeframe=self.timeframe, since=since, limit=limit)
                if not candles:
                    break
                all_candles.extend(candles)
                since = candles[-1][0] + 1
                backoff_sec = max(2.0, backoff_sec * 0.5)
                time.sleep(exchange.rateLimit / 1000)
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
    def _fetch_funding_history(self, exchange, symbol, since_ms):
        all_funding = []
        since = since_ms
        while since < exchange.milliseconds():
            try:
                rates = exchange.fetch_funding_rate_history(symbol, since=since, limit=200)
                if not rates:
                    break
                all_funding.extend(rates)
                since = rates[-1]['timestamp'] + 1
                time.sleep(exchange.rateLimit / 1000)
            except Exception:
                time.sleep(2)
                break
        if not all_funding:
            return pd.DataFrame(columns=['timestamp', 'funding_rate'])
        df = pd.DataFrame([{'timestamp': f['timestamp'], 'funding_rate': f['fundingRate']} for f in all_funding])
        df.drop_duplicates(subset=['timestamp'], inplace=True)
        return df.sort_values('timestamp')

    # FUNCTION - Descarga el historial de open interest
    def _fetch_open_interest_history(self, exchange, symbol, since_ms):
        all_oi = []
        limit = 200
        step_ms = limit * self.tf_ms
        start = since_ms
        errors = 0
        while start < exchange.milliseconds():
            end = start + step_ms
            try:
                oi_records = exchange.fetch_open_interest_history(
                    symbol, timeframe=self.timeframe, since=start, limit=limit,
                    params={'endTime': end}
                )
                for item in oi_records or []:
                    ts = item.get('timestamp')
                    oi_val = item.get('openInterestAmount') or item.get('openInterest') or item.get('info', {}).get('openInterest')
                    if ts is not None and oi_val is not None:
                        all_oi.append({'timestamp': int(ts), 'open_interest': float(oi_val)})
                start = end
                time.sleep(exchange.rateLimit / 1000)
            except Exception:
                errors += 1
                time.sleep(2)
                if errors >= 5:
                    break
                start = end
        df = pd.DataFrame(all_oi, columns=['timestamp', 'open_interest'])
        if not df.empty:
            df.drop_duplicates(subset=['timestamp'], inplace=True)
            df.sort_values('timestamp', inplace=True)
        return df

    # FUNCTION - Sincroniza el caché de un símbolo
    def sync_raw_data(self, symbol, days_back):
        clean_symbol = symbol.replace("/USDT:USDT", "")
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        cutoff_ms = now_ms - days_back * 24 * 60 * 60 * 1000
        # Busca el rango de datos en caché
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT MIN(timestamp), MAX(timestamp) FROM ohlcv_raw WHERE symbol = :sym"),
                {"sym": clean_symbol}
            ).fetchone()
        min_ts, max_ts = (row[0], row[1]) if row else (None, None)
        if min_ts is not None and min_ts.tzinfo is None:
            min_ts = min_ts.replace(tzinfo=timezone.utc)
        if max_ts is not None and max_ts.tzinfo is None:
            max_ts = max_ts.replace(tzinfo=timezone.utc)
        # Si el caché no cubre la ventana pedida, refetch completo
        needs_backfill = (
            min_ts is None
            or int(min_ts.timestamp() * 1000) > cutoff_ms + 2 * 24 * 3600 * 1000
        )
        if needs_backfill or max_ts is None:
            since_ms = cutoff_ms
        else:
            since_ms = max(cutoff_ms, int(max_ts.timestamp() * 1000))
        exchange = ccxt.bybit({'enableRateLimit': True, 'options': {'defaultType': 'linear'}})
        raw_df = self._fetch_ohlcv(exchange, symbol, since_ms)
        if raw_df is None or raw_df.empty:
            if max_ts is not None:
                return clean_symbol, 0, None
            return clean_symbol, 0, "Sin datos OHLCV"
        # Descarta la vela en formación
        raw_df = raw_df[raw_df['timestamp'] + self.tf_ms <= now_ms]
        if raw_df.empty:
            return clean_symbol, 0, None
        funding_df = self._fetch_funding_history(exchange, symbol, since_ms - 24 * 3600 * 1000)
        oi_df = self._fetch_open_interest_history(exchange, symbol, since_ms - 24 * 3600 * 1000)
        if not funding_df.empty:
            raw_df = pd.merge_asof(raw_df, funding_df, on='timestamp', direction='backward')
        else:
            raw_df['funding_rate'] = np.nan
        if not oi_df.empty:
            raw_df = pd.merge_asof(raw_df, oi_df, on='timestamp', direction='backward')
        else:
            raw_df['open_interest'] = np.nan
        raw_df['funding_rate'] = raw_df['funding_rate'].ffill()
        raw_df['open_interest'] = raw_df['open_interest'].ffill()
        raw_df['symbol'] = clean_symbol
        raw_df['timestamp'] = pd.to_datetime(raw_df['timestamp'], unit='ms', utc=True)
        self._upsert(self.ohlcv_table, raw_df[['symbol', 'timestamp', 'open', 'high', 'low', 'close', 'volume', 'funding_rate', 'open_interest']])
        return clean_symbol, len(raw_df), None

    # FUNCTION - Carga el crudo cacheado de un símbolo
    def _load_raw(self, clean_symbol, days_back):
        cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
        query = text("""
            SELECT timestamp, open, high, low, close, volume, funding_rate, open_interest
            FROM ohlcv_raw
            WHERE symbol = :sym AND timestamp >= :cutoff
            ORDER BY timestamp
        """)
        return pd.read_sql(query, self.engine, params={"sym": clean_symbol, "cutoff": cutoff})

    # ===========================================
    # FASE 2: ETIQUETADO Y CÁLCULO DE FEATURES.
    # ===========================================

    # FUNCTION - Se usa el contexto de BTC para los features cruzados.
    def _btc_context(self, btc_raw):
        if btc_raw is None or btc_raw.empty:
            return None
        ctx = pd.DataFrame({'timestamp': btc_raw['timestamp']})
        c = btc_raw['close']
        ctx['btc_ret_1'] = c.pct_change(1) * 100
        ctx['btc_ret_12'] = c.pct_change(12) * 100
        ctx['btc_ret_24'] = c.pct_change(24) * 100
        ctx['btc_ret_96'] = c.pct_change(96) * 100
        ctx['btc_ret_288'] = c.pct_change(288) * 100
        return ctx

    # FUNCTION - Calcula todos los features de forma vectorizada
    def compute_features(self, df, btc_ctx):
        df = df.copy()
        o, h, l, c, v = df['open'], df['high'], df['low'], df['close'], df['volume']
        # Retornos multi-horizonte
        for w in [1, 3, 6, 12, 24, 48, 96, 288, 672]:
            df[f'ret_{w}'] = c.pct_change(w) * 100
        df['ret_1_lag_1'] = df['ret_1'].shift(1)
        df['ret_1_lag_2'] = df['ret_1'].shift(2)
        # Geometría de la vela
        candle_range = (h - l).replace(0, np.nan)
        df['body_pct'] = (c - o) / candle_range
        df['upper_wick_pct'] = (h - np.maximum(c, o)) / candle_range
        df['lower_wick_pct'] = (np.minimum(c, o) - l) / candle_range
        df['close_pos'] = (c - l) / candle_range
        # Volatilidad
        prev_close = c.shift(1)
        tr = pd.concat([h - l, (h - prev_close).abs(), (l - prev_close).abs()], axis=1).max(axis=1)
        atr = tr.ewm(alpha=1/14, adjust=False).mean()
        df['atr_pct'] = (atr / c) * 100
        df['atr_ratio'] = atr / atr.rolling(96, min_periods=48).mean()
        logret = np.log(c / prev_close)
        rv_24 = logret.rolling(24).std()
        rv_96 = logret.rolling(96, min_periods=48).std()
        df['rv_24'] = rv_24 * 100
        df['vol_ratio_24_96'] = rv_24 / (rv_96 + 1e-12)
        sma20 = c.rolling(20).mean()
        sd20 = c.rolling(20).std()
        df['bb_pos'] = (c - sma20) / (2 * sd20 + 1e-12)
        df['bb_width'] = (4 * sd20 / sma20) * 100
        # Tendencia
        ema50 = c.ewm(span=50, adjust=False).mean()
        ema200 = c.ewm(span=200, adjust=False).mean()
        df['dist_ema_50'] = (c / ema50 - 1) * 100
        df['dist_ema_200'] = (c / ema200 - 1) * 100
        df['ema_50_slope'] = (ema50 / ema50.shift(5) - 1) * 100
        df['ema_200_slope'] = (ema200 / ema200.shift(5) - 1) * 100
        delta = c.diff()
        gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
        loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
        rsi = 100 - (100 / (1 + gain / (loss + 1e-10)))
        df['rsi'] = rsi
        df['rsi_slope'] = rsi.diff(3)
        up_move = h - h.shift(1)
        down_move = l.shift(1) - l
        plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=df.index)
        minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=df.index)
        tr_rma = tr.ewm(alpha=1/14, adjust=False).mean()
        plus_di = 100 * plus_dm.ewm(alpha=1/14, adjust=False).mean() / (tr_rma + 1e-12)
        minus_di = 100 * minus_dm.ewm(alpha=1/14, adjust=False).mean() / (tr_rma + 1e-12)
        dx = (abs(plus_di - minus_di) / (plus_di + minus_di + 1e-10)) * 100
        adx = dx.ewm(alpha=1/14, adjust=False).mean()
        df['adx'] = adx
        df['adx_slope'] = adx.diff(3)
        # Estructura de rango (Donchian)
        for w in [20, 96, 672]:
            hh = h.rolling(w, min_periods=w // 2).max()
            ll = l.rolling(w, min_periods=w // 2).min()
            df[f'donchian_pos_{w}'] = (c - ll) / (hh - ll + 1e-12)
            if w > 20:
                df[f'dist_high_{w}'] = (hh / c - 1) * 100
                df[f'dist_low_{w}'] = (c / ll - 1) * 100
        # Volumen
        df['rvol_20'] = v / (v.rolling(20).mean() + 1e-12)
        df['vol_z_96'] = (v - v.rolling(96, min_periods=48).mean()) / (v.rolling(96, min_periods=48).std() + 1e-12)
        signed_vol = np.sign(c - o) * v
        df['cvd_24'] = signed_vol.rolling(24).sum() / (v.rolling(24).sum() + 1e-12)
        df['cvd_96'] = signed_vol.rolling(96, min_periods=48).sum() / (v.rolling(96, min_periods=48).sum() + 1e-12)
        # Derivados
        f = df['funding_rate']
        df['funding_z'] = (f - f.rolling(2880, min_periods=288).mean()) / (f.rolling(2880, min_periods=288).std() + 1e-12)
        oi = df['open_interest']
        for w in [4, 24, 96]:
            base = oi.shift(w)
            df[f'oi_chg_{w}'] = np.where(base > 0, (oi / base - 1) * 100, np.nan)
            df[f'oi_chg_{w}'] = pd.Series(df[f'oi_chg_{w}'], index=df.index).clip(-50, 50)
        # Contexto cruzado con BTC
        if btc_ctx is not None:
            df = df.merge(btc_ctx, on='timestamp', how='left')
        else:
            for col in ['btc_ret_1', 'btc_ret_12', 'btc_ret_24', 'btc_ret_96', 'btc_ret_288']:
                df[col] = np.nan
        df['rel_str_24'] = df['ret_24'] - df['btc_ret_24']
        df['rel_str_96'] = df['ret_96'] - df['btc_ret_96']
        df['btc_corr_96'] = df['ret_1'].rolling(96, min_periods=48).corr(df['btc_ret_1'])
        # Temporales
        df['hour'] = df['timestamp'].dt.hour
        df['day_week'] = df['timestamp'].dt.dayofweek
        # Limpieza de infinitos
        df = df.replace([np.inf, -np.inf], np.nan)
        return df

    # FUNCTION - Etiquetado (1, -1, 0)
    def labeling(self, df, forward_candles=16, atr_multiplier=1.5):
        if df is None or df.empty or len(df) <= forward_candles + 1:
            return None
        n = len(df)
        H = int(forward_candles)
        close = df['close'].values.astype(float)
        high = df['high'].values.astype(float)
        low = df['low'].values.astype(float)
        atr_frac = df['atr_pct'].values.astype(float) / 100.0
        upper = close * (1 + atr_frac * atr_multiplier)
        lower = close * (1 - atr_frac * atr_multiplier)
        valid_n = n - H
        # Ventanas futuras
        fut_high = sliding_window_view(high, H)[1:valid_n + 1]
        fut_low = sliding_window_view(low, H)[1:valid_n + 1]
        hit_up = fut_high >= upper[:valid_n, None]
        hit_dn = fut_low <= lower[:valid_n, None]
        up_any = hit_up.any(axis=1)
        dn_any = hit_dn.any(axis=1)
        up_first = np.where(up_any, hit_up.argmax(axis=1), H + 1)
        dn_first = np.where(dn_any, hit_dn.argmax(axis=1), H + 1)
        label = np.zeros(valid_n, dtype=float)
        label[up_first < dn_first] = 1
        label[dn_first < up_first] = -1
        label[up_any & dn_any & (up_first == dn_first)] = np.nan
        # Retorno futuro
        fwd_ret = (close[H:H + valid_n] / close[:valid_n] - 1) * 100
        fwd_ret = np.where(label == 1, atr_frac[:valid_n] * atr_multiplier * 100, fwd_ret)
        fwd_ret = np.where(label == -1, -atr_frac[:valid_n] * atr_multiplier * 100, fwd_ret)
        df = df.iloc[:valid_n].copy()
        df['result'] = label
        df['forward_return_pct'] = fwd_ret
        df = df.dropna(subset=['result']).copy()
        df['result'] = df['result'].astype(int)
        return df

    # FUNCTION - Construye el dataset final del símbolo
    def build_dataset(self, symbol, days_back, btc_ctx, forward_candles, atr_multiplier):
        clean_symbol = symbol.replace("/USDT:USDT", "")
        raw = self._load_raw(clean_symbol, days_back)
        if raw is None or len(raw) < 300:
            return clean_symbol, None, "Datos crudos insuficientes"
        feats = self.compute_features(raw, btc_ctx)
        labeled = self.labeling(feats, forward_candles, atr_multiplier)
        if labeled is None or labeled.empty:
            return clean_symbol, None, "Sin etiquetas válidas"
        core_cols = ['ret_96', 'ret_672', 'dist_ema_200', 'donchian_pos_96', 'atr_ratio']
        labeled = labeled.dropna(subset=core_cols).copy()
        if labeled.empty:
            return clean_symbol, None, "Sin datos tras warmup"
        labeled['snapshot_id'] = SNAPSHOT_ID
        labeled['symbol'] = clean_symbol
        labeled = labeled.rename(columns={'close': 'close_price'})
        output_cols = (
            ['timestamp', 'snapshot_id', 'symbol', 'close_price']
            + NUMERIC_FEATURES
            + ['hour', 'day_week', 'result', 'forward_return_pct']
        )
        result_df = labeled[output_cols].copy()
        result_df = result_df.astype(object).where(pd.notnull(result_df), None)
        self._upsert(self.features_table, result_df)
        return clean_symbol, len(result_df), None

    # ==========================
    # FASE 3: MINADO COMPLETO.
    # ==========================

    # FUNCTION - Inicia el proceso de minado completo
    def start_mining(self, days_back=730, forward_candles=16, atr_multiplier=1.5):
        start_time = time.time()
        print(f"⛏️  INICIANDO MINADO {SNAPSHOT_ID}")
        print(f"⚡️  Símbolos: {len(self.symbols)}")
        print(f"⏳  Ventana: {days_back} días")
        print(f"🎯  Horizonte: {forward_candles} velas")
        print(f"🛡️  Barrera: {atr_multiplier}xATR")
        print("==================================================")
        # FASE 1
        print("🟢  FASE 1: Sincronizando OHLCV + derivados...")
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {executor.submit(self.sync_raw_data, s, days_back): s for s in self.symbols}
            for future in as_completed(futures):
                clean_symbol, n_rows, error = future.result()
                if error:
                    print(f"❌  {clean_symbol}: {error}")
                else:
                    print(f"✅  {clean_symbol}: {n_rows} velas nuevas sincronizadas.")
        # FASE 2
        print("🟢  FASE 2: Calculando features y etiquetas...")
        btc_raw = self._load_raw('BTC', days_back)
        btc_ctx = self._btc_context(btc_raw)
        if btc_ctx is None:
            print("⚠️  Sin datos de BTC: los features cruzados quedarán nulos.")
        total_rows = 0
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(self.build_dataset, s, days_back, btc_ctx, forward_candles, atr_multiplier): s
                for s in self.symbols
            }
            for future in as_completed(futures):
                clean_symbol, n_rows, error = future.result()
                if error:
                    print(f"❌  {clean_symbol}: {error}")
                else:
                    total_rows += n_rows
                    print(f"✅  {clean_symbol}: {n_rows} filas etiquetadas en ml_features.")
        print("==================================================")
        print(f"🏁  MINADO TERMINADO: {total_rows:,} filas en {time.time() - start_time:.2f} segundos.")

if __name__ == "__main__":
    miner = QuantaDataMiner()
    # Horizonte de 24h (96 velas de 15m) con barreras de 6xATR (~2%)
    miner.start_mining(days_back=730, forward_candles=96, atr_multiplier=6.0)
