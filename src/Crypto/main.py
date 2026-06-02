import asyncio
import argparse
import time
import json
import csv
import os
from datetime import datetime, timezone
from account import Account
from monitor import Monitor
# Importa los microservicios
from core.market_analyzer import MarketAnalyzer
from core.state_manager import StateManager
from core.risk_manager import RiskManager
from core.circuit_breaker import CircuitBreaker
from core.telegram import Telegram
from core.database_manager import DatabaseManager
# Importa las estrategias
from strategies.momentum_breakout import MomentumBreakout
from strategies.bollinger import BollingerReversion

class CryptoOrchestrator:
    """
    El cerebro del bot, se encarga de orquestar todos los microservicios y estrategias.
    """
    # FUNCTION - Inicializa el orquestador
    def __init__(self, config_path="config.json", csv_trades="crypto_trades.csv", csv_results="crypto_results.csv", debug=False, csv_enabled=False):
        # Carga de Configuración del JSON
        self.config = self.load_config(config_path)
        self.symbols = self.config['trading']['symbols']
        self.min_conviction = self.config['trading']['min_conviction_to_trade']
        self.sleep_interval = self.config['trading']['sleep_interval_seconds']
        self.timeframe = self.config['trading']['timeframe']
        self.max_open_positions = self.config['trading']['max_open_positions']
        self.max_open_positions_strategy = self.config['trading']['max_open_positions_strategy']
        self.atr_window = self.config['strategy_parameters']['atr_filter']['window']
        # Abre la conexión al exchange
        self.account = Account()
        # Instancia la clase de Monitor
        self.monitor = Monitor(self.account.exchange)
        # Instancia los Microservicios Core
        self.analyzer = MarketAnalyzer(self.config)
        self.state = StateManager(self.config)
        self.risk = RiskManager(self.config)
        self.db = DatabaseManager()
        self.telegram = Telegram(state_manager=self.state, db_manager=self.db, orchestrator=self)
        self.circuit_breaker = CircuitBreaker(config=self.config, state_manager=self.state, notifier=self.telegram)
        self.telegram.circuit_breaker = self.circuit_breaker
        # Instancia las Estrategias
        p_mom = self.config['strategy_parameters']['momentum_pullback']
        p_boll = self.config['strategy_parameters']['bollinger_reversion']
        self.momentum_strats = {
            sym: MomentumBreakout(symbol=sym,
                                lookback=p_mom['lookback'],
                                rsi_window=p_mom['rsi_window'],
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
                                    rsi_window=p_boll['rsi_window'],
                                    rsi_oversold=p_boll['rsi_oversold'],
                                    rsi_overbought=p_boll['rsi_overbought'])
            for sym in self.symbols
        }
        # Crea el CSV para el análisis y monitoreo
        self.csv_trades = csv_trades
        self.csv_results = csv_results
        self.csv_enabled = csv_enabled
        if csv_enabled:
            self.init_csv_trades()
            self.init_csv_results()
        # Heartbeat para Docker healthcheck
        self.heartbeat_file = "heartbeat.txt"
        # Variables de estado dinámico
        self.trade_lock = asyncio.Lock()
        self.current_open_positions = 0
        self.current_available_capital = 0.0

    # FUNCTION - Carga el archivo de configuración
    def load_config(self, path):
        try:
            with open(path, 'r') as file:
                return json.load(file)
        except Exception as e:
            print(f"❌  Error crítico: No se pudo cargar {path}. Detalles: {e}")
            self.telegram.error_alert(f"Error crítico: No se pudo cargar {path}")
            exit(1)

    # FUNCTION - Inicializa el CSV de los trades para el análisis y visualización de datos
    def init_csv_trades(self):
        if not os.path.exists(self.csv_trades):
            with open(self.csv_trades, mode='w', newline='') as file:
                writer = csv.writer(file)
                writer.writerow(["Timestamp", "TradeID", "Symbol", "Side", "EntryPrice", "EntryUSD",
                                "Strategy", "Score", "StopLossUSD", "TrailingStopActivation",
                                "TrailingStopTP", "ADX", "ATR", "ATR_AVG", "RVOL", "EMA200", "RSI"])
    
    # FUNCTION - Inicializa el CSV de los resultados para el análisis y visualización de datos
    def init_csv_results(self):
        if not os.path.exists(self.csv_results):
            with open(self.csv_results, mode='w', newline='') as file:
                writer = csv.writer(file)
                writer.writerow(["Timestamp", "TradeID", "Symbol", "Side", "Strategy", "Result", "PnL", "PnL_USD"]) 

    # FUNCTION - Registra una operación en el CSV
    def log_trade(self, trade_id, symbol, side, entry_price, entry_amount, strategy, score, sl=0, ts_activation=0, tp=0, stats=None):
        timestamp = datetime.now(timezone.utc).strftime('%Y/%m/%d-%H:%M:%S')
        try:
            if stats is None:
                raise ValueError("No hay estadísticas disponibles")
            # Parsea a float y redondea los valores
            def safe_round(value, decimals=4):
                try:
                    return round(float(value), decimals)
                except (ValueError, TypeError):
                    return 0
            # Extraer y redondea los valores
            row = [
                timestamp,
                trade_id,
                symbol,
                side,
                safe_round(entry_price),
                safe_round(entry_amount),
                strategy,
                score,
                safe_round(sl),
                ts_activation,
                tp,
                safe_round(stats.get('adx', 0)),
                safe_round(stats.get('atr', 0)),
                safe_round(stats.get('atr_avg', 0)),
                safe_round(stats.get('rvol', 0)),
                safe_round(stats.get('ema200', 0)),
                safe_round(stats.get('rsi', 0))
            ]
            # Escribe en el CSV
            with open(self.csv_trades, mode='a', newline='') as file:
                writer = csv.writer(file)
                writer.writerow(row)
        except Exception as e:
            print(f"❌  Error escribiendo en log: {e}")
            self.telegram.error_alert(f"Error escribiendo en el log de trades")

    # FUNCTION - Registra un resultado en el CSV
    def log_result(self, trade_id, symbol, side, strategy, result, pnl, pnl_usd):
        timestamp = datetime.now(timezone.utc).strftime('%Y/%m/%d-%H:%M:%S')
        try:
            with open(self.csv_results, mode='a', newline='') as file:
                writer = csv.writer(file)
                writer.writerow([timestamp, trade_id, symbol, side, strategy, result, pnl, pnl_usd])
        except Exception as e:
            print(f"❌  Error escribiendo en log: {e}")
            self.telegram.error_alert(f"Error escribiendo en el log de resultados")

    # FUNCTION - Escribe el archivo de heartbeat para Docker healthcheck
    def _write_heartbeat(self):
        try:
            with open(self.heartbeat_file, 'w') as f:
                f.write(str(time.time()))
        except Exception:
            pass

    # FUNCTION - Obtiene el capital disponible tras cada ciclo
    async def _fetch_available_capital(self):
        try:
            balance = await asyncio.to_thread(self.account.exchange.fetch_balance, {'type': 'unified'})
            try:
                raw_info = balance['info']['result']['list'][0]
                return float(raw_info.get('totalAvailableBalance', 0.0))
            except (KeyError, IndexError):
                usdt = balance.get('USDT', {})
                return float(usdt.get('free') or 0.0)
        except Exception as e:
            print(f"❌  Error obteniendo balance: {e}")
            self.telegram.error_alert(f"Error obteniendo balance")
            return 0.0

    # FUNCTION - Obtiene el capital libre y el capital total tras cada ciclo
    async def _fetch_account_balances(self):
        try:
            balance = await asyncio.to_thread(self.account.exchange.fetch_balance, {'type': 'unified'})
            try:
                # Intenta extraer la data cruda de la Cuenta Unificada de Bybit
                raw_info = balance['info']['result']['list'][0]
                available_capital = float(raw_info.get('totalAvailableBalance', 0.0))
                total_equity = float(raw_info.get('totalEquity', 0.0))
                return available_capital, total_equity
            except (KeyError, IndexError):
                # Fallback estándar de CCXT
                usdt = balance.get('USDT', {})
                return float(usdt.get('free') or 0.0), float(usdt.get('total') or 0.0)
        except Exception as e:
            print(f"❌  Error obteniendo balances: {e}")
            self.telegram.error_alert(f"Error obteniendo balances")
            return 0.0, 0.0

    # FUNCTION - Ejecuta la orden
    async def execute_order(self, snapshot_id, symbol, side, score, current_price, stats, notes="", trade_regime="MOMENTUM"):
        try:
            # Obtiene los valores de entrada con RiskManager
            conviction = abs(score)
            atr = stats.get('atr', 0)
            quantity, sl_price, sl, ts_activation, tp = self.risk.calculate_entry_params(
                side, current_price, atr, self.current_available_capital, conviction, trade_regime
            )
            # Verifica si la cantidad es 0
            if quantity == 0: 
                print(f"🚧  {symbol}: Position sizing retornó 0. Abortando.")
                return False, 0.0
            # Formateo de Precisión de CCXT
            formatted_qty = await asyncio.to_thread(self.account.exchange.amount_to_precision, symbol, quantity)
            formatted_sl = await asyncio.to_thread(self.account.exchange.price_to_precision, symbol, sl_price)
            # Verifica el mínimo de inversión permitido
            market = self.account.exchange.market(symbol)
            min_qty = market['limits']['amount']['min']
            if float(formatted_qty) < min_qty:
                print(f"⚠️   Cantidad calculada ({formatted_qty}) menor al mínimo ({min_qty}). Ajustando...")
                formatted_qty = await asyncio.to_thread(self.account.exchange.amount_to_precision, symbol, min_qty)
                # Verifica si es seguro entrar con la cantidad mínima
                sl_distance_usd = abs(current_price - sl_price)
                projected_loss = float(formatted_qty) * sl_distance_usd
                max_loss_pct =  self.current_available_capital * self.risk.risk_pct
                # Si la pérdida proyectada es mayor al máximo permitido, se aborta la orden
                if projected_loss > max_loss_pct:
                    print(f"🚧  {symbol}: Pérdida proyectada ({projected_loss}) mayor al máximo permitido ({max_loss_pct}). Abortando.")
                    return False, 0.0             
            # Verificación de margen antes de enviar
            if not self.risk.verify_margin(float(formatted_qty), current_price, self.current_available_capital, leverage=10):
                print(f"🚧  {symbol}: Margen insuficiente para la posición calculada. Abortando.")
                return False, 0.0
            notional = float(formatted_qty) * current_price
            required_margin = notional / 10
            # Calcular la cantidad invertida en USDT
            usdt_value = float(formatted_qty) * current_price
            usdt_value_str = f"${usdt_value:.2f} USDT"
            # Parámetros del Stop Loss del exchange
            params = {
                'stopLoss': formatted_sl,
                'positionIdx': 0 
            }
            print(f"🔥  ENVIANDO ORDEN: {side.upper()} {usdt_value_str} de {symbol} | SL en: {formatted_sl} (Score: {score})")
            # Ejecución en Bybit
            order = await asyncio.to_thread(
                self.account.exchange.create_market_order, symbol, side, formatted_qty, params=params
            )
            # Verificación del Fill
            fill_price, slippage_pct = self._verify_fill(order, current_price, symbol)
            # Registro en StateManager
            trade_id = f"{symbol.split('/')[0]}_{int(time.time())}"
            actual_entry = fill_price or current_price
            entry_atr_distance_pct = abs(actual_entry - sl_price) / actual_entry
            # Registro en el State Manager
            await self.state.register_trade(
                trade_id=trade_id,
                symbol=symbol, 
                side=side, 
                entry_price=actual_entry, 
                quantity=float(formatted_qty), 
                strategy=notes,
                entry_atr_distance_pct=entry_atr_distance_pct,
                sl_price=float(formatted_sl)
            )
            # Registro del trade en la base de datos
            now = datetime.now(timezone.utc)
            await self.db.log_trade_entry(
                trade_id=trade_id,
                snapshot_id=snapshot_id,
                symbol=symbol.replace("/USDT:USDT", ""),
                strategy=notes.replace(" ", "_"),
                strategy_score=score,
                side=side.upper(),
                entry_time=now,
                entry_price=actual_entry,
                entry_usd=usdt_value,
                quantity=float(formatted_qty),
                stop_loss=sl,
                trailing_stop_act=ts_activation,
                trailing_stop_tp=tp
            )
            # Registro en el CSV
            if self.csv_enabled:
                self.log_trade(trade_id=trade_id,
                            symbol=symbol.replace("/USDT:USDT", ""),
                            side=side.upper(),
                            entry_price=f"{current_price:.4f}",
                            entry_amount=usdt_value,
                            strategy=notes.replace(" ", "_"),
                            score=score,
                            sl=sl,
                            ts_activation=ts_activation,
                            tp=tp,
                            stats=stats
                )
            # Notifica por Telegram
            self.telegram.trade_alert(symbol.replace("/USDT:USDT", ""), side, usdt_value, notes, score)
            print(f"✅  Orden registrada ({notes}) | Fill: {fill_price} | Slippage: {slippage_pct:.4f}%" if fill_price else f"✅  Orden registrada ({notes})")
            return True, required_margin
        except Exception as e:
            print(f"❌  Error ejecutando orden para {symbol}: {e}")
            self.telegram.error_alert(f"Error ejecutando orden para {symbol}")
            return False, 0.0

    # FUNCTION - Verifica que la orden se haya ejecutado correctamente del lado del exchange
    def _verify_fill(self, order, expected_price, symbol):
        try:
            # Se obtiene el estado de la orden
            status = order.get('status', 'unknown')
            # Se verifica que la orden se haya ejecutado correctamente
            if status not in ('closed', 'filled'):
                print(f"⚠️   {symbol}: Orden no confirmada como filled. Status: {status}")
            # Se obtiene el precio de ejecución
            fill_price = float(order.get('average') or order.get('price') or 0)
            # Se verifica que el precio de ejecución sea válido
            if fill_price > 0 and expected_price > 0:
                slippage_pct = abs(fill_price - expected_price) / expected_price * 100
                if slippage_pct > 0.5:
                    print(f"⚠️   {symbol}: Slippage elevado: {slippage_pct:.4f}% (Esperado: {expected_price}, Real: {fill_price})")
                return fill_price, slippage_pct
            return fill_price, 0.0
        except Exception as e:
            print(f"❌  {symbol}: No se pudo verificar el fill: {e}")
            self.telegram.error_alert(f"No se pudo verificar el fill de la orden {symbol}")
            return None, None

    # FUNCTION - Gestiona las posiciones abiertas
    async def manage_open_positions(self, positions, debug=False):
        # Itera sobre cada posición
        open_positions = [p for p in positions if float(p['contracts']) > 0]
        print(f"📊  Posiciones abiertas: {len(open_positions)}\n")
        for position in open_positions:
            if debug:
                print(f"👉  Verificando la posición {position.get('symbol')}")
            try:
                # Obtiene los datos de la posición
                symbol = position['symbol']
                current_pnl_usd = float(position.get('unrealizedPnl') or 0.0)
                pos_side = position['side']
                qty = position['contracts']
                all_positions = await self.state.get_all_open_positions()
                trade_regime = all_positions.get(symbol, {}).get('strategy', 'UNKNOWN')
                # Calcula el PnL en base al precio de entrada y el precio actual
                entry_price = float(position.get('entryPrice') or 0.0)
                mark_price = float(position.get('markPrice') or 0.0)
                raw_pct = position.get('percentage')
                if raw_pct is not None:
                    current_pnl_pct = float(raw_pct) / 100
                elif entry_price > 0 and mark_price > 0:
                    direction = 1 if pos_side.lower() in ['buy', 'long'] else -1
                    current_pnl_pct = direction * (mark_price - entry_price) / entry_price
                else:
                    current_pnl_pct = 0.0
                current_pnl_str = f"{current_pnl_pct*100:.2f}%"
                current_pnl_usd_str = f"${current_pnl_usd:.2f}"
                if debug:
                    if current_pnl_pct > 0:
                        print(f"🤑  {position.get('symbol')} ganando {current_pnl_str} ({current_pnl_usd_str})")
                    else:
                        print(f"😓  {position.get('symbol')} perdiendo {current_pnl_str} ({current_pnl_usd_str})")
                # Actualiza la marca de agua
                max_pnl = await self.state.update_highest_pnl(symbol, current_pnl_pct)
                # RiskManager audita si hay que cerrar la posición
                exit_reason = self.risk.evaluate_exit_conditions(
                    symbol=symbol,
                    current_pnl_pct=current_pnl_pct,
                    max_pnl_pct=max_pnl,
                    side=pos_side,
                    entry_price=entry_price,
                    mark_price=float(position.get('markPrice') or 0.0),
                    entry_atr_distance_pct=await self.state.get_entry_atr_distance_pct(symbol),
                    trade_regime=trade_regime,
                    debug=debug
                )
                # El Orquestador ejecuta el cierre si recibe una razón
                if exit_reason:
                    if debug:
                        print(f"🎯  Orden de cierre recibida: {exit_reason}")
                    print(f"🧯  CIERRE INICIADO: {symbol} [{current_pnl_str}] Motivo: {exit_reason}")
                    await self.close_position(symbol, pos_side, qty, 
                                            pnl_str=current_pnl_str, pnl_usd_str=current_pnl_usd_str, 
                                            notes=exit_reason)
                    # Se activa el cooldown si la posición se cerró por Stop Loss
                    is_loss = exit_reason == "SL"
                    if is_loss:
                        await self.state.trigger_cooldown(symbol)
                        await self.circuit_breaker.record_trade_result(current_pnl_usd)
                    else:
                        await self.circuit_breaker.record_trade_result(current_pnl_usd)
            except Exception as e:
                print(f"❌  Error gestionando posición de {position.get('symbol', '?')}: {e}")
                self.telegram.error_alert(f"Error gestionando posición {symbol}")
        # Retorna el número de posiciones abiertas         
        return len(open_positions)

    # FUNCTION - Cierra una posición
    async def close_position(self, symbol, current_side, qty, pnl_str="", pnl_usd_str="", notes=""):
        try:
            # Determina la dirección de cierre
            close_side = 'sell' if current_side.lower() in ['buy', 'long'] else 'buy'
            params = {'reduceOnly': True}
            # Ejecuta la orden de cierre
            order = await asyncio.to_thread(self.account.exchange.create_market_order, symbol, close_side, qty, params=params)
            all_positions = await self.state.get_all_open_positions()
            trade_id = all_positions.get(symbol, {}).get('trade_id', 'UNKNOWN')
            strategy = all_positions.get(symbol, {}).get('strategy', 'UNKNOWN')
            # Registra el cierre en la base de datos
            await self.db.log_trade_exit(
                trade_id=trade_id,
                exit_result=notes.upper(),
                pnl_usd=pnl_usd_str.replace("$", ""),
                pnl_pct=pnl_str.replace("%", "")
            )
            # Registra el cierre en el CSV
            if self.csv_enabled:
                self.log_result(
                    trade_id=trade_id,
                    symbol=symbol.replace("/USDT:USDT", ""),
                    side=current_side.upper(),
                    strategy=strategy.replace(" ", "_"),
                    result=notes.upper(),
                    pnl=pnl_str,
                    pnl_usd=pnl_usd_str)
            # Limpieza del estado local
            await self.state.close_position(symbol, trigger_cooldown=False)
            # Envía la alerta de cierre
            self.telegram.close_alert(symbol.replace("/USDT:USDT", ""), notes.upper(), pnl_usd_str, pnl_str)
            print(f"✅  Posición de {symbol} cerrada exitosamente.\n")
        except Exception as e:
            print(f"❌  Error cerrando posición de {symbol}: {e}")
            self.telegram.error_alert("Error cerrando posición de {symbol}")

    # FUNCTION - Analiza la moneda y direcciona según corresponde
    async def analyze_single_crypto(self, symbol, open_symbols, take_snapshot, snapshot_id, debug=False):
        if debug:
            print(f"🔍  Empezando análisis de {symbol}...\n")
        # Extracción de Datos con Monitor
        df = await asyncio.to_thread(self.monitor.get_historical_bars, symbol, timeframe=self.timeframe)
        if df.empty: 
            if debug:
                print(f"⚠️   {symbol} no tiene datos en su DataFrame.")
            return
        # Analiza el mercado con el MarketAnalyzer
        market_state = self.analyzer.evaluate_market(df)
        # Obtiene el régimen
        regime = market_state.get('regime')
        reason = market_state.get('reason')
        # Obtiene el puntaje y la dirección
        direction = market_state.get('allowed_direction')
        current_price = market_state.get('close')
        market_score = market_state.get('score')
        # Direcciona la orden a la estrategia correspondiente
        total_result = 0
        notes = ""
        rsi_value = 0.0
        if regime == "MOMENTUM":
            signal_data = self.momentum_strats[symbol].generate_signal(df, direction, market_score)
            total_result = signal_data['signal'] * signal_data['conviction']
            notes = "Momentum Breakout"
            rsi_value = signal_data['rsi']
            if debug:
                print(f"🎖️  {symbol} - {regime}.")
                print(f"   {symbol} - {reason}\n")
        elif regime == "BOLLINGER":
            signal_data = self.bollinger_strats[symbol].generate_signal(df, direction, market_score)
            total_result = signal_data['signal'] * signal_data['conviction']
            notes = "Bollinger Reversion"
            rsi_value = signal_data['rsi']
            if debug:
                print(f"🎖️  {symbol} - {regime}.")
                print(f"   {symbol} - {reason}\n")
        else:
            rsi_value = market_state.get('rsi')
        if take_snapshot:
            # Obtiene las métricas completas
            stats = {
                'adx': market_state.get('adx'),
                'atr': market_state.get('atr_pct'),
                'atr_avg': market_state.get('atr_avg_pct'),
                'rvol': market_state.get('rvol'),
                'ema200': market_state.get('ema_slope'),
                'rsi': rsi_value
            }
            now = datetime.now(timezone.utc)
            # Registra las métricas en la base de datos
            await self.db.log_market_metrics(
                timestamp=now,
                snapshot_id=snapshot_id,
                symbol=symbol.replace("/USDT:USDT", ""),
                close_price=current_price,
                stats=stats,
                regime_detected=regime,
                market_score=total_result
            )
        # Filtros Rápidos (Sobreexposición y Cooldown)
        if symbol in open_symbols: 
            if debug:
                print(f"🔒  {symbol} ya tiene una posición abierta.")
            return
        if await self.state.is_on_cooldown(symbol): 
            if debug:
                print(f"🥶  {symbol} está en cooldown.")
            return
        if regime == "SKIP": 
            if debug:
                print(f"⏭️   {symbol} - SKIP.")
                print(f"    {symbol} - {reason}\n")
            return
        # Filtro de sobreexposición por activos correlacionados
        if await self.state.has_candle_exposure(regime, direction):
            if debug:
                print(f"🛑  Ya existe un trade activo para {regime} en dirección {direction} dentro de esta vela. Saltando {symbol}.")
            return
        # Arroja el veredicto del activo
        if total_result != 0:
            print("\n" + "-"*50)
            print(f"⚖️   Veredicto {symbol} | Régimen: {regime} | Dirección: {direction}")
            print(f"⚖️   Puntaje Total: {total_result}")
            print("-"*50 + "\n")
        else:
            if debug:
                strat_note = signal_data.get('note', 'N/A')
                print(f"⭕  {symbol} - Veredicto de {regime} con puntaje 0 [{strat_note}]\n")
        # Ejecuta la orden
        if abs(total_result) >= self.min_conviction:
            stats = {
                'adx': market_state.get('adx'),
                'atr': market_state.get('atr'),
                'atr_avg': market_state.get('atr_avg'),
                'rvol': market_state.get('rvol'),
                'ema200': market_state.get('ema_slope'),
                'rsi': rsi_value
            }
            side = 'buy' if total_result > 0 else 'sell'
            # Adquiere el candado antes de operar para evitar choques
            async with self.trade_lock:
                # Doble check del límite de posiciones
                if self.current_open_positions >= self.max_open_positions:
                    print(f"🛑  Límite de {self.max_open_positions} posiciones alcanzado. Ignorando señal de {symbol}.")
                    return
                # Obtiene el número de posiciones abiertas por estrategia
                momentum_trades = 0
                bollinger_trades = 0
                all_positions = await self.state.get_all_open_positions()
                for pos_data in all_positions.values():
                    saved_strategy = pos_data.get('strategy', '').upper()
                    if 'MOMENTUM' in saved_strategy:
                        momentum_trades += 1
                    elif 'BOLLINGER' in saved_strategy:
                        bollinger_trades += 1
                if regime == 'MOMENTUM' and momentum_trades >= self.max_open_positions_strategy:
                    print(f"🚨  Sobreexposición: Límite de {self.max_open_positions_strategy} posiciones de MOMENTUM alcanzado. Ignorando {symbol}.")
                    return
                elif regime == 'BOLLINGER' and bollinger_trades >= self.max_open_positions_strategy:
                    print(f"🚨  Sobreexposición: Límite de {self.max_open_positions_strategy} posiciones de BOLLINGER alcanzado. Ignorando {symbol}.")
                    return
                # Doble check de filtro de sobreexposición por vela
                if await self.state.has_candle_exposure(regime, direction):
                    print(f"🚨  Ya se ejecutó un trade {regime} {direction} mientras procesábamos. Cancelando {symbol}.")
                    return
                # Ejecuta la orden y evalúa si fue exitosa
                success, margin_used = await self.execute_order(
                    snapshot_id, symbol, side, total_result, current_price, stats, notes=notes, trade_regime=regime
                )
                # Si Bybit aceptó la orden, actualiza la memoria instantáneamente
                if success:
                    self.current_open_positions += 1
                    self.current_available_capital -= margin_used
                    await self.state.register_candle_exposure(regime, direction)
                    if debug:
                        print(f"📉  Memoria actualizada: {self.current_open_positions}/{self.max_open_positions} posiciones. Saldo restante: ${self.current_available_capital:.2f}")

    # FUNCTION - Verifica que el estado local coincida con el exchange
    async def fetch_open_positions(self, bybit_symbols):
        # Auditoría de estado, verifica que el estado local coincida con el exchange
        all_positions = await self.state.get_all_open_positions()
        json_symbols = list(all_positions.keys())
        for sym in json_symbols:
            if sym not in bybit_symbols:
                # Recupera la info del State
                pos_info = all_positions.get(sym, {})
                qty_audit = pos_info.get('quantity', 0)
                entry_audit = pos_info.get('entry_price', 0)
                strat_audit = pos_info.get('strategy', 'N/A')
                side_audit = pos_info.get('side', 'buy').lower()
                sl_audit = pos_info.get('sl_price', 0)
                # Cálculo del PnL y PnL USD asumiendo ejecución en el SL
                pnl_usd = 0.0
                pnl_pct = 0.0
                if entry_audit > 0 and sl_audit > 0:
                    # Posición Long
                    if side_audit in ['buy', 'long']:
                        pnl_usd = (sl_audit - entry_audit) * qty_audit
                        pnl_pct = (sl_audit - entry_audit) / entry_audit
                    # Posición Short
                    else: 
                        pnl_usd = (entry_audit - sl_audit) * qty_audit
                        pnl_pct = (entry_audit - sl_audit) / entry_audit
                pnl_str = f"{pnl_pct * 100:.2f}%"
                msg = f"🧹  Auditoría: {sym} tocó SL en Bybit. Registrando pérdida real: {pnl_str} (${pnl_usd:.2f})"
                print(msg)
                # Pasa la perdida al Circuit Breaker
                await self.circuit_breaker.record_trade_result(pnl_usd)
                pnl_usd_str = f"${pnl_usd:.2f}"
                trade_id = all_positions.get(sym, {}).get('trade_id', 'UNKNOWN')
                # Registra el cierre en la base de datos
                await self.db.log_trade_exit(
                    trade_id=trade_id,
                    exit_result="SL",
                    pnl_usd=pnl_usd,
                    pnl_pct=pnl_pct
                )
                # Registro del cierre en el CSV
                if self.csv_enabled:
                    self.log_result(
                        trade_id=trade_id,
                        symbol=sym.replace("/USDT:USDT", ""),
                        side=side_audit.upper(),
                        strategy=strat_audit.replace(" ", "_"),
                        result="SL",
                        pnl=pnl_str,
                        pnl_usd=pnl_usd_str
                    )
                # Limpieza del estado y activación del Cooldown
                await self.state.close_position(sym, trigger_cooldown=True)
                # Notificación a Telegram
                self.telegram.close_alert(sym.replace("/USDT:USDT", ""), "SL", pnl_usd_str, pnl_str)
        # Registra posiciones huérfanas
        for sym in bybit_symbols:
            if sym not in json_symbols:
                print(f"⚠️   Auditoría: {sym} está en Bybit pero no en JSON. Sincronizando...")
                new_trade_id = f"{sym.split('/')[0]}_{int(time.time())}"
                await self.state.register_trade(
                    trade_id=new_trade_id, symbol=sym, side="unknown", entry_price=0, quantity=0, strategy="Orphan/Manual", sl_price=0.0
                )

    # FUNCTION - Lógica de liquidación de posiciones el viernes por la tarde
    async def friday_liquidation(self, positions):
        open_positions = [p for p in positions if float(p['contracts']) > 0]
        now = datetime.now(timezone.utc)
        liq = False
        # Si es viernes y pasaron las 20:50 UTC
        if now.weekday() == 4 and now.hour == 20 and now.minute >= 50:
            if len(open_positions) > 0:
                print(f"🪓  LIQUIDACIÓN DE VIERNES: Cerrando {len(open_positions)} posiciones al mercado.")
                for position in open_positions:
                    # Obtiene los datos de la posición
                    symbol = position['symbol']
                    current_pnl_usd = float(position.get('unrealizedPnl') or 0.0)
                    pos_side = position['side']
                    qty = position['contracts']
                    # Calcula el PnL en base al precio de entrada y el precio actual
                    entry_price = float(position.get('entryPrice') or 0.0)
                    mark_price = float(position.get('markPrice') or 0.0)
                    raw_pct = position.get('percentage')
                    if raw_pct is not None:
                        current_pnl_pct = float(raw_pct) / 100
                    elif entry_price > 0 and mark_price > 0:
                        direction = 1 if pos_side.lower() in ['buy', 'long'] else -1
                        current_pnl_pct = direction * (mark_price - entry_price) / entry_price
                    else:
                        current_pnl_pct = 0.0
                    current_pnl_str = f"{current_pnl_pct*100:.2f}%"
                    current_pnl_usd_str = f"${current_pnl_usd:.2f}"
                    # Llama la función de cierre de la posición
                    await self.close_position(symbol, pos_side, qty,
                                            pnl_str=current_pnl_str, pnl_usd_str=current_pnl_usd_str,
                                            notes="FRIDAY_LIQUIDATION")
                liq = True
            else:
                print(f"🪓  LIQUIDACIÓN DE VIERNES: No hay posiciones abiertas.")
                liq = False
        return liq

    # FUNCTION - Ciclo Principal
    async def run_cycle(self, debug=False):
        print("\n" + "="*50)
        print(f"\n🚀  INICIANDO CICLO DE MERCADO CRIPTO [{time.strftime('%X')}]\n")
        for attempt in range(3):
            try:
                # Heartbeat para Docker
                self._write_heartbeat()
                # Verifica si se debe tomar el snapshot del cierre de velas
                take, snapshot_id = await self.state.prepare_snapshot()
                if take:
                    print(f"📸  Tomando snapshot del cierre de velas... ID: {snapshot_id}")
                # Circuit Breaker
                available_capital, total_equity = await self._fetch_account_balances()
                self.current_available_capital = available_capital
                await self.circuit_breaker.update_equity(total_equity)
                await self.circuit_breaker.is_friday_afternoon()
                if not self.circuit_breaker.can_trade():
                    msg = f"🔐  CIRCUIT BREAKER ACTIVADO. Bot en modo solo-cierre."
                    print(msg)
                    # Solo gestiona las posiciones abiertas
                    positions = await asyncio.to_thread(self.account.exchange.fetch_positions)
                    bybit_symbols = [p['symbol'] for p in positions if float(p['contracts']) > 0]
                    # Sincroniza los estados
                    await self.fetch_open_positions(bybit_symbols)
                    await self.manage_open_positions(positions, debug)
                    liq = await self.friday_liquidation(positions)
                    if liq:
                        await asyncio.sleep(10)
                        await self.telegram.send(message="*BOT EN REPOSO DE FIN DE SEMANA*\n🥱😪😴💤", level="INFO")
                    break
                # Fetch de posiciones
                positions = await asyncio.to_thread(self.account.exchange.fetch_positions)
                bybit_symbols = [p['symbol'] for p in positions if float(p['contracts']) > 0]
                await self.fetch_open_positions(bybit_symbols)
                # Monitoreo de salidas
                self.current_open_positions = await self.manage_open_positions(positions, debug)
                # Control del número de posiciones
                if self.current_open_positions >= self.max_open_positions:
                    print(f"🔐  Se alcanzó el límite de posiciones ({self.max_open_positions}). Bot en modo solo-cierre.\n")
                    break
                # Análisis de entradas cuando hay una nueva vela
                if take:
                    # Se crea un semáforo para controlar la concurrencia
                    sem = asyncio.Semaphore(3)
                    if debug:
                        print(f"\n\n🚦  Semáforo activado para 3 análisis a la vez.\n")
                    async def limited_analyze(sym):
                        # Inicia el análisis, solo 3 a la vez
                        async with sem:
                            await self.analyze_single_crypto(sym, bybit_symbols, take, snapshot_id, debug)
                    # Ejecuta el análisis asíncrono
                    results = await asyncio.gather(*[limited_analyze(sym) for sym in self.symbols], return_exceptions=True)
                    # Detecta fallos silenciosos
                    for sym, res in zip(self.symbols, results):
                        if isinstance(res, Exception):
                            print(f"❌  Error analizando {sym}: {type(res).__name__} - {res}")
                            self.telegram.error_alert(f"Error analizando {sym}")
                else:
                    print("⏳  Velas aún en formación...")
                # Rompe el bucle para que inicie un nuevo ciclo
                break
            except Exception as e:
                wait = 2 ** attempt * 30
                error_msg = f"❌  Error en el ciclo (intento {attempt+1}/3): {e}"
                print(error_msg)
                if attempt == 2:
                    self.telegram.error_alert(f"3 intentos fallidos consecutivos: {e}")
                print(f"⏳  Reintentando en {wait} segundos...")
                await asyncio.sleep(wait)
        print(f"\n🏁  CICLO TERMINADO [{time.strftime('%X')}]")
        print("\n" + "="*50)

# FUNCTION - Recibe los argumentos de la terminal
def parse_args():
    parser = argparse.ArgumentParser(description="Crypto Trading Bot")
    parser.add_argument('-f', '--config-file', type=str, default="config.json", help='Path to the configuration file')
    parser.add_argument('-d', '--debug', action='store_true', help='Enable debug mode')
    parser.add_argument('--csv', action='store_true', help='Enable CSV writing')
    return parser.parse_args()

# FUNCTION - Main
async def main():
    args = parse_args()
    if args.debug:
        print("⚙️  Modo Debug activado")
    bot = CryptoOrchestrator(config_path=args.config_file, debug=args.debug, csv_enabled=args.csv)
    await bot.db.connect()
    bot.account.account_details()
    if not await bot.state.verify_redis_connection():
        raise SystemExit("El bot no puede operar sin Redis.")
    telegram_listener_task = asyncio.create_task(bot.telegram.start_listener())
    await bot.telegram.send(message="*BOT INICIADO*\n🏇🏇🏇🏁", level="INFO")
    try:
        while True:
            # Check del timer del Circuit Breaker
            await bot.circuit_breaker.check_reset_timer()
            await bot.run_cycle(debug=args.debug)
            await asyncio.sleep(bot.sleep_interval)
    finally:
        telegram_listener_task.cancel()
        await bot.telegram.close()
        await bot.db.close()

# MAIN THREAD
if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n⛔  Bot detenido manualmente.")