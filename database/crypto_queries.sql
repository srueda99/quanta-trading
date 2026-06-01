SELECT SUM(pnl_usd) FROM public.trades WHERE strategy='Momentum_Breakout';
SELECT SUM(pnl_usd) FROM public.trades WHERE strategy='Bollinger_Reversion';
SELECT COUNT(*) FROM public.trades WHERE exit_result='TS';
SELECT 
    t.trade_id,
    t.symbol,
    t.side,
    t.entry_price,
    t.exit_result,
    t.pnl_usd,
    m.snapshot_id,
    m.day_week,
    m.rsi,
    m.adx,
    m.rvol,
    m.ema_slope,
    m.regime_detected
FROM trades t
INNER JOIN market_metrics m 
    ON t.snapshot_id = m.snapshot_id 
   AND t.symbol = m.symbol
WHERE t.trade_id = 'ROSE_1780058719';