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
from core.notifier import Notifier
# Importa las estrategias
from strategies.momentum_breakout import MomentumBreakout
from strategies.bollinger import BollingerReversion

class CryptoOrchestrator:
    """
    El cerebro del bot, se encarga de orquestar todos los microservicios y estrategias.
    """
    # FUNCTION - Inicializa el orquestador
    def __init__(self, config_path="config.json", csv_path="crypto_log.csv", debug=False):
        # Carga de Configuración del JSON
        self.config = self.load_config(config_path)
        self.symbols = self.config['trading']['symbols']
        self.min_conviction = self.config['trading']['min_conviction_to_trade']
        self.sleep_interval = self.config['trading']['sleep_interval_seconds']
        self.timeframe = self.config['trading']['timeframe']
        self.max_open_positions = self.config['trading']['max_open_positions']
        self.atr_window = self.config['strategy_parameters']['atr_filter']['window']
        # Abre la conexión al exchange
        self.account = Account()
        # Instancia la clase de Monitor
        self.monitor = Monitor(self.account.exchange)
        # Instancia los Microservicios Core
        self.analyzer = MarketAnalyzer(self.config)
        self.state = StateManager(self.config)
        self.risk = RiskManager(self.config)
        self.circuit_breaker = CircuitBreaker(self.config)
        self.notifier = Notifier()
        # Instancia las Estrategias
        p_mom = self.config['strategy_parameters']['momentum_pullback']
        p_boll = self.config['strategy_parameters']['bollinger_reversion']
        self.momentum_strats = {
            sym: MomentumBreakout(sym, lookback=p_mom['lookback'], rsi_window=p_mom['rsi_window'], rsi_max=p_mom['rsi_max'], rsi_min=p_mom['rsi_min'], pullback_multiplier=p_mom['pullback_multiplier'], atr_window=self.atr_window) 
            for sym in self.symbols
        }
        self.bollinger_strats = {
            sym: BollingerReversion(sym, window=p_boll['window'], std_dev=p_boll['std_dev'], 
                                    rsi_window=p_boll['rsi_window'], rsi_oversold=p_boll['rsi_oversold'], 
                                    rsi_overbought=p_boll['rsi_overbought']) 
            for sym in self.symbols
        }
        # Crea el CSV para el análisis y monitoreo
        self.csv_file = csv_path
        self.init_csv_log()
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
            exit(1)

    # FUNCTION - Inicializa el CSV para el análisis y visualización de datos
    def init_csv_log(self):
        if not os.path.exists(self.csv_file):
            with open(self.csv_file, mode='w', newline='') as file:
                writer = csv.writer(file)
                writer.writerow(["Timestamp", "Symbol", "Side", "Quantity", "Entry_Price", "Fill_Price", 
                                 "SL_Price", "Slippage_Pct", "Strategy_Score", "PnL_Pct", "PnL_USD", "Notes"])

    # FUNCTION - Registra una operación en el CSV
    def log_trade(self, symbol, side, qty, score, entry_price="", fill_price="", sl_price="", 
                  slippage="", pnl="", pnl_usd="", notes=""):
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        try:
            with open(self.csv_file, mode='a', newline='') as file:
                writer = csv.writer(file)
                writer.writerow([timestamp, symbol, side, qty, entry_price, fill_price, 
                                 sl_price, slippage, score, pnl, pnl_usd, notes])
        except Exception as e:
            print(f"❌  Error escribiendo en log: {e}")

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
            print(f"❌ Error obteniendo balances: {e}")
            return 0.0, 0.0

    # FUNCTION - Ejecuta la orden
    async def execute_order(self, symbol, side, score, current_price, atr, notes="", trade_regime="MOMENTUM"):
        try:
            # Obtiene los valores de entrada con RiskManager
            conviction = abs(score)
            quantity, sl_price = self.risk.calculate_entry_params(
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
            usdt_value = f"${usdt_value:.2f} USDT"
            # Parámetros del Stop Loss del exchange
            params = {
                'stopLoss': formatted_sl,
                'positionIdx': 0 
            }
            print(f"🔥  ENVIANDO ORDEN: {side.upper()} {usdt_value} de {symbol} | SL en: {formatted_sl} (Score: {score})")
            # Ejecución en Bybit
            order = await asyncio.to_thread(
                self.account.exchange.create_market_order, symbol, side, formatted_qty, params=params
            )
            # Verificación del Fill
            fill_price, slippage_pct = self._verify_fill(order, current_price, symbol)
            # Registro en StateManager
            actual_entry = fill_price or current_price
            entry_atr_distance_pct = abs(actual_entry - sl_price) / actual_entry
            self.state.register_trade(
                symbol=symbol, 
                side=side, 
                entry_price=actual_entry, 
                quantity=float(formatted_qty), 
                strategy=notes,
                entry_atr_distance_pct=entry_atr_distance_pct,
                sl_price=float(formatted_sl)
            )
            # Registro en el CSV
            self.log_trade(symbol, side.upper(), usdt_value, score, 
                          entry_price=f"{current_price:.4f}", 
                          fill_price=f"{fill_price:.4f}" if fill_price else "N/A",
                          sl_price=formatted_sl,
                          slippage=f"{slippage_pct:.4f}%" if slippage_pct is not None else "N/A",
                          notes=notes)
            # Notifica por Telegram
            self.notifier.trade_alert(symbol, side, usdt_value, fill_price or current_price, notes)
            print(f"✅  Orden registrada ({notes}) | Fill: {fill_price} | Slippage: {slippage_pct:.4f}%" if fill_price else f"✅  Orden registrada ({notes})")
            return True, required_margin
        except Exception as e:
            error_msg = f"❌  Error ejecutando orden para {symbol}: {e}"
            print(error_msg)
            self.notifier.error_alert(error_msg)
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
                trade_regime = self.state.open_positions.get(symbol, {}).get('strategy', 'UNKNOWN')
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
                max_pnl = self.state.update_highest_pnl(symbol, current_pnl_pct)
                # RiskManager audita si hay que cerrar la posición
                exit_reason = self.risk.evaluate_exit_conditions(
                    symbol=symbol,
                    current_pnl_pct=current_pnl_pct,
                    max_pnl_pct=max_pnl,
                    side=pos_side,
                    entry_price=entry_price,
                    mark_price=float(position.get('markPrice') or 0.0),
                    entry_atr_distance_pct=self.state.get_entry_atr_distance_pct(symbol),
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
                    is_loss = exit_reason == "SL_FALLBACK"
                    if is_loss:
                        self.state.trigger_cooldown(symbol)
                        self.circuit_breaker.record_trade_result(current_pnl_usd)
                    else:
                        self.circuit_breaker.record_trade_result(current_pnl_usd)
            except Exception as e:
                print(f"❌  Error gestionando posición de {position.get('symbol', '?')}: {e}")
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
            self.log_trade(symbol, "CLOSE", qty, "N/A", pnl=pnl_str, pnl_usd=pnl_usd_str, notes=notes)
            self.notifier.trade_alert(symbol, f"CLOSE ({notes})", qty, 0, notes)
            print(f"✅  Posición de {symbol} cerrada exitosamente.\n")
            # Limpieza del estado local (sin cooldown automático — el orquestador decide)
            self.state.close_position(symbol, trigger_cooldown=False)
        except Exception as e:
            error_msg = f"❌  Error cerrando posición de {symbol}: {e}"
            print(error_msg)
            self.notifier.error_alert(error_msg)

    # FUNCTION - Analiza la moneda y direcciona según corresponde
    async def analyze_single_crypto(self, symbol, open_symbols, debug=False):
        if debug:
            print(f"🔍  Empezando análisis de {symbol}...\n")
        # Filtros Rápidos (Sobreexposición y Cooldown)
        if symbol in open_symbols: 
            if debug:
                print(f"🔒  {symbol} ya tiene una posición abierta.")
            return
        if self.state.is_on_cooldown(symbol): 
            if debug:
                print(f"🥶  {symbol} está en cooldown.")
            return
        # Extracción de Datos con Monitor
        df = await asyncio.to_thread(self.monitor.get_historical_bars, symbol, timeframe=self.timeframe)
        if df.empty: 
            if debug:
                print(f"⚠️   {symbol} no tiene datos en su DataFrame.")
            return
        # Analiza el mercado con el MarketAnalyzer
        market_state = self.analyzer.evaluate_market(df)
        regime = market_state.get('regime')
        reason = market_state.get('reason')
        if regime == "SKIP": 
            if debug:
                print(f"⏭️   {symbol} - SKIP.")
                print(f"    {symbol} - {reason}\n")
            return
        direction = market_state.get('allowed_direction')
        current_price = market_state.get('close')
        current_atr = market_state.get('atr')
        # Direcciona la orden a la estrategia correspondiente
        total_result = 0
        notes = ""
        if regime == "MOMENTUM":
            signal_data = self.momentum_strats[symbol].generate_signal(df, direction)
            total_result = signal_data['signal'] * signal_data['conviction']
            notes = "Momentum Breakout"
            if debug:
                print(f"🎖️   {symbol} - {regime}.")
                print(f"    {symbol} - {reason}\n")
        elif regime == "BOLLINGER":
            signal_data = self.bollinger_strats[symbol].generate_signal(df, direction)
            total_result = signal_data['signal'] * signal_data['conviction']
            notes = "Bollinger Reversion"
            if debug:
                print(f"🎖️   {symbol} - {regime}.")
                print(f"    {symbol} - {reason}\n")
        # Arroja el veredicto del activo
        if total_result != 0:
            print("\n" + "-"*50)
            print(f"⚖️   Veredicto {symbol} | Régimen: {regime} | Dirección: {direction}")
            print(f"⚖️   Puntaje Total: {total_result}")
            print("-"*50 + "\n")
        else:
            if debug:
                print(f"⭕  {symbol} - Veredicto de {regime} con puntaje 0 [{signal_data['note']}]\n")
        # Ejecuta la orden
        if abs(total_result) >= self.min_conviction:
            side = 'buy' if total_result > 0 else 'sell'
            # Adquiere el candado antes de operar para evitar choques
            async with self.trade_lock:
                # Doble check del límite de posiciones
                if self.current_open_positions >= self.max_open_positions:
                    print(f"🛑  Freno dinámico: Límite de {self.max_open_positions} posiciones alcanzado. Ignorando señal de {symbol}.")
                    return
                # Ejecuta la orden y evalúa si fue exitosa
                success, margin_used = await self.execute_order(
                    symbol, side, total_result, current_price, current_atr, notes=notes, trade_regime=regime
                )
                # Si Bybit aceptó la orden, actualiza la memoria instantáneamente
                if success:
                    self.current_open_positions += 1
                    self.current_available_capital -= margin_used
                    if debug:
                        print(f"📉  Memoria actualizada: {self.current_open_positions}/{self.max_open_positions} posiciones. Saldo restante: ${self.current_available_capital:.2f}")

    # FUNCTION - Verifica que el estado local coincida con el exchange
    async def fetch_open_positions(self, bybit_symbols):
        # Auditoría de estado, verifica que el estado local coincida con el exchange
        json_symbols = list(self.state.open_positions.keys())
        for sym in json_symbols:
            if sym not in bybit_symbols:
                # Recupera la info del State
                pos_info = self.state.open_positions.get(sym, {})
                qty_audit = pos_info.get('quantity', 0)
                entry_audit = pos_info.get('entry_price', 0)
                strat_audit = pos_info.get('strategy', 'Unknown')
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
                self.circuit_breaker.record_trade_result(pnl_usd)
                # Registro en CSV con datos exactos
                self.log_trade(
                    symbol=sym, 
                    side="CLOSE", 
                    qty=qty_audit, 
                    score="N/A", 
                    entry_price=f"{entry_audit:.4f}",
                    fill_price=f"{sl_audit:.4f}",
                    pnl=pnl_str,
                    pnl_usd=f"${pnl_usd:.2f}",
                    notes=f"SL_EXCHANGE ({strat_audit})"
                )
                # Notificación a Telegram
                self.notifier.trade_alert(
                    symbol=sym, 
                    side="SL_EXCHANGE", 
                    qty=f"{qty_audit}", 
                    price=sl_audit, 
                    strategy=strat_audit
                )
                # Limpia el archivo state.json local y activa Cooldown
                self.state.close_position(sym, trigger_cooldown=True)
        # Registra posiciones huérfanas
        for sym in bybit_symbols:
            if sym not in json_symbols:
                print(f"⚠️   Auditoría: {sym} está en Bybit pero no en JSON. Sincronizando...")
                self.state.register_trade(
                    symbol=sym, side="unknown", entry_price=0, quantity=0, strategy="Orphan/Manual", sl_price=0.0
                )

    # FUNCTION - Ciclo Principal
    async def run_cycle(self, debug=False):
        print("\n" + "="*50)
        print(f"\n🚀  INICIANDO CICLO DE MERCADO CRIPTO [{time.strftime('%X')}]\n")
        for attempt in range(3):
            try:
                # Heartbeat para Docker
                self._write_heartbeat()
                # Circuit Breaker
                available_capital, total_equity = await self._fetch_account_balances()
                self.current_available_capital = available_capital
                self.circuit_breaker.update_equity(total_equity)
                if not self.circuit_breaker.can_trade():
                    msg = f"🔐  CIRCUIT BREAKER ACTIVADO. Bot en modo solo-cierre."
                    print(msg)
                    # Solo gestiona las posiciones abiertas
                    positions = await asyncio.to_thread(self.account.exchange.fetch_positions)
                    bybit_symbols = [p['symbol'] for p in positions if float(p['contracts']) > 0]
                    # Sincroniza los estados
                    await self.fetch_open_positions(bybit_symbols)
                    await self.manage_open_positions(positions, debug)
                    self.state.flush()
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
                    self.state.flush()
                    break
                # Análisis de entrada, se crea un semáforo para controlar la concurrencia
                sem = asyncio.Semaphore(3)
                if debug:
                    print(f"\n\n🚦  Semáforo activado para 3 análisis a la vez.\n")
                async def limited_analyze(sym):
                    # Inicia el análisis, solo 3 a la vez
                    async with sem:
                        await self.analyze_single_crypto(sym, bybit_symbols, debug)
                # Ejecuta el análisis asíncronamente
                await asyncio.gather(*[limited_analyze(sym) for sym in self.symbols], return_exceptions=True)
                # Flush de estado para escribir en disco
                self.state.flush()
                break
            except Exception as e:
                wait = 2 ** attempt * 30
                error_msg = f"❌  Error en el ciclo (intento {attempt+1}/3): {e}"
                print(error_msg)
                if attempt == 2:
                    self.notifier.error_alert(f"3 intentos fallidos consecutivos: {e}")
                print(f"⏳  Reintentando en {wait} segundos...")
                await asyncio.sleep(wait)
        print(f"\n🏁  CICLO TERMINADO [{time.strftime('%X')}]")
        print("\n" + "="*50)

# FUNCTION - Recibe los argumentos de la terminal
def parse_args():
    parser = argparse.ArgumentParser(description="Crypto Trading Bot")
    parser.add_argument('-f', '--config-file', type=str, default="config.json", help='Path to the configuration file')
    parser.add_argument('-o', '--csv-file', type=str, default="crypto_log.csv", help='Path to the CSV file')
    parser.add_argument('-d', '--debug', action='store_true', help='Enable debug mode')
    return parser.parse_args()

# FUNCTION - Main
async def main():
    args = parse_args()
    if args.debug:
        print("⚙️  Modo Debug activado")
    bot = CryptoOrchestrator(config_path=args.config_file, debug=args.debug)
    bot.account.account_details()
    # Reseteo diario del circuit breaker a medianoche UTC
    last_reset_day = datetime.now(timezone.utc).day
    while True:
        # Check de reseteo diario
        current_day = datetime.now(timezone.utc).day
        if current_day != last_reset_day:
            bot.circuit_breaker.reset_daily()
            last_reset_day = current_day
            print("🛡️  Circuit Breaker reseteado (nuevo día UTC).")    
        await bot.run_cycle(debug=args.debug)
        await asyncio.sleep(bot.sleep_interval)

# MAIN THREAD
if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n⛔  Bot detenido manualmente.")