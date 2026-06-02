CREATE EXTENSION IF NOT EXISTS timescaledb;

-- TABLA DE TRADES --
CREATE TABLE trades (
    id SERIAL PRIMARY KEY,
    trade_id VARCHAR(50) UNIQUE NOT NULL,
    snapshot_id VARCHAR(20) NOT NULL,
    symbol VARCHAR(20) NOT NULL,
    strategy VARCHAR(50) NOT NULL,
    strategy_score INT NOT NULL,
    side VARCHAR(10) NOT NULL,
    status VARCHAR(20) NOT NULL,
    -- Entrada
    entry_time TIMESTAMPTZ NOT NULL,
    day_week VARCHAR(10) NOT NULL,
    entry_price NUMERIC(18, 4) NOT NULL,
    entry_usd NUMERIC(18, 4) NOT NULL,
    quantity NUMERIC(18, 4) NOT NULL,
    stop_loss NUMERIC(18, 4) NOT NULL,
    trailing_stop_act NUMERIC(18, 4) NOT NULL,
    trailing_stop_tp NUMERIC(18, 4) NOT NULL,
    -- Salida
    exit_time TIMESTAMPTZ,
    exit_result VARCHAR(20),
    pnl_usd NUMERIC(12, 4),
    pnl_pct NUMERIC(8, 4),
    created_at TIMESTAMPTZ DEFAULT (NOW() AT TIME ZONE 'UTC'),
    updated_at TIMESTAMPTZ DEFAULT (NOW() AT TIME ZONE 'UTC')
);

-- TABLA DE MERCADO --
CREATE TABLE market_metrics (
    timestamp TIMESTAMPTZ NOT NULL,
    snapshot_id VARCHAR(20) NOT NULL,
    symbol VARCHAR(20) NOT NULL,
    day_week INT NOT NULL,
    close_price NUMERIC(18, 4) NOT NULL,
    rsi NUMERIC(5, 2) NOT NULL,
    rvol NUMERIC(6, 4) NOT NULL,
    adx NUMERIC(5, 2) NOT NULL,
    atr NUMERIC(18, 4) NOT NULL,
    atr_avg NUMERIC(18, 4) NOT NULL,
    ema_slope NUMERIC(12, 4) NOT NULL,
    regime_detected VARCHAR(20) NOT NULL,
    market_score INT NOT NULL,
    -- ID compuesto
    PRIMARY KEY (timestamp, symbol)
);

-- Hipertabla de Mercado con TimescaleDB --
DO $$ 
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM timescaledb_information.hypertables 
        WHERE hypertable_name = 'market_metrics'
    ) THEN
        PERFORM create_hypertable('market_metrics', 'timestamp');
    END IF;
END $$;

-- Índices operacionales --
CREATE INDEX idx_trades_symbol ON trades(symbol);
CREATE INDEX idx_trades_status ON trades(status);
CREATE INDEX idx_trades_snapshot ON trades(snapshot_id);
CREATE INDEX idx_metrics_day_week ON market_metrics(day_week);
CREATE INDEX idx_metrics_snapshot ON market_metrics (snapshot_id);
CREATE INDEX idx_metrics_timestamp_desc ON market_metrics (timestamp DESC, symbol);