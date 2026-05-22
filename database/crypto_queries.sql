SELECT SUM(pnl_usd) FROM public.trades WHERE strategy='Momentum_Breakout';
SELECT SUM(pnl_usd) FROM public.trades WHERE strategy='Bollinger_Reversion';
SELECT COUNT(*) FROM public.trades WHERE exit_result='TS';