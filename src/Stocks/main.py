import asyncio
import time
import json
import csv
import os
import pandas as pd
from datetime import datetime
from account import Account
from monitor import Monitor
from alpaca.trading.requests import MarketOrderRequest
from alpaca.trading.enums import OrderSide, TimeInForce
# Importa las estrategias matemáticas
from strategies.vwap_reversion import VWAPReversion
from strategies.momentum_breakout import MomentumBreakout
from strategies.stat_arbitrage import StatArbitrage

class Orquestador:
    # FUNCTION - Inicializa el orquestador
    def __init__(self, config_path="config.json"):
        # Se carga la configuración completa desde el JSON
        self.config = self.load_config(config_path)
        self.symbols = self.config['trading']['symbols']
        self.pairs = self.config['trading']['pairs']
        self.min_conviction = self.config['trading']['min_conviction_to_trade']
        self.sleep_interval = self.config['trading']['sleep_interval_seconds']
        self.timeframe = self.config['trading']['timeframe']
        # Se inicializan las conexiones
        self.account = Account()
        self.monitor = Monitor(self.account.api_key, self.account.secret_key)
        # Se extraen los parámetros
        params_vwap = self.config['strategy_parameters']['vwap']
        params_mom = self.config['strategy_parameters']['momentum']
        params_arb = self.config['strategy_parameters']['arbitrage']
        # Diccionario en memoria para rastrear el punto máximo de ganancia
        self.highest_pnl = {}
        # Se instancian las estrategias
        self.vwap_strats = {
            sym: VWAPReversion(sym, threshold=params_vwap['threshold']) 
            for sym in self.symbols
        }
        self.momentum_strats = {
            sym: MomentumBreakout(sym, lookback=params_mom['lookback'], vol_multiplier=params_mom['vol_multiplier']) 
            for sym in self.symbols
        }
        self.arbitrage_strats = {
            f"{p[0]}_{p[1]}": StatArbitrage(p[0], p[1], window=params_arb['window'], z_threshold=params_arb['z_threshold']) 
            for p in self.pairs
        }
        # Se prepara el archivo CSV
        self.csv_file = "stocks_log.csv"
        self.init_csv_log()

    # FUNCTION - Carga la configuración
    def load_config(self, path):
        try:
            with open(path, 'r') as file:
                return json.load(file)
        except Exception as e:
            print(f"❌  Error crítico: No se pudo cargar {path}. Detalles: {e}")
            exit(1)

    # FUNCTION - Inicializa el archivo CSV
    def init_csv_log(self):
        if not os.path.exists(self.csv_file):
            with open(self.csv_file, mode='w', newline='') as file:
                writer = csv.writer(file)
                writer.writerow(["Timestamp", "Symbol", "Side", "Quantity", "Strategy_Score", "PnL", "PnL_USD", "Notes"])

    # FUNCTION - Registra la operación
    def log_trade(self, symbol, side, qty, score, pnl="", pnl_usd="", notes=""):
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        try:
            with open(self.csv_file, mode='a', newline='') as file:
                writer = csv.writer(file)
                side_str = side.name if hasattr(side, 'name') else side
                writer.writerow([timestamp, symbol, side_str, qty, score, pnl, pnl_usd, notes])
        except Exception as e:
            print(f"⚠️  Error escribiendo en log: {e}")

    # FUNCTION - Ejecuta la orden
    async def execute_order(self, symbol, side, score, notes=""):
        # Obtiene el monto base del JSON (en USD)
        base_amount = self.config['trading']['position_sizing']['base_amount_usd']
        # Obtiene el monto máximo del JSON (en USD)
        max_amount = self.config['trading']['position_sizing']['max_amount_usd']
        # Calcula la inversión dinámica basada en la convicción
        investment_amount = round(base_amount * (abs(score) / self.min_conviction), 2)
        # Limita la inversión al monto máximo
        if investment_amount > max_amount:
            investment_amount = max_amount
        # Envía la orden a la API de Alpaca
        try:
            print(f"🚀  ENVIANDO ORDEN: {side.name} ${investment_amount} USD de {symbol} (Score: {score})")
            order_data = MarketOrderRequest(
                symbol=symbol,
                notional=investment_amount,
                side=side,
                time_in_force=TimeInForce.DAY
            )
            await asyncio.to_thread(self.account.trading_client.submit_order, order_data=order_data)
            # Guarda el registro de la orden exitosa
            self.log_trade(symbol, side, f"${investment_amount}", score, pnl="", pnl_usd="", notes=notes)
            print("✅  Orden registrada en stocks_log.csv")
        except Exception as e:
            print(f"❌  Error ejecutando orden para {symbol}: {e}")

    # FUNCTION - Gestión de Riesgo (TS/SL)
    async def manage_open_positions(self):
        open_positions = 0
        try:
            # Obtiene todas las posiciones abiertas
            positions = await asyncio.to_thread(self.account.trading_client.get_all_positions)
            open_positions = len(positions)
            # Obtiene los límites de riesgo del JSON
            sl_limit = self.config['risk_management']['stop_loss_pct']
            ts_activation = self.config['risk_management']['trailing_activation_pct']
            ts_distance = self.config['risk_management']['trailing_distance_pct']
            # Limpia de la memoria los símbolos que ya no están en el portafolio
            pos_symbols = [p.symbol for p in positions]
            self.highest_pnl = {sym: val for sym, val in self.highest_pnl.items() if sym in pos_symbols}
            # Itera sobre las posiciones abiertas
            for position in positions:
                symbol = position.symbol
                current_pnl_pct = float(position.unrealized_plpc)
                current_pnl_str = f"{current_pnl_pct*100:.2f}%"
                current_pnl_usd = float(position.unrealized_pl)
                current_pnl_usd_str = f"${current_pnl_usd:.2f}"
                # Actualiza el máximo histórico de ganancia
                if symbol not in self.highest_pnl:
                    self.highest_pnl[symbol] = current_pnl_pct
                elif current_pnl_pct > self.highest_pnl[symbol]:
                    self.highest_pnl[symbol] = current_pnl_pct
                max_pnl = self.highest_pnl[symbol]
                # Lógica de Stop Loss (SL)
                if current_pnl_pct <= sl_limit:
                    print(f"🛡️   STOP LOSS ACTIVADO: {symbol} [{current_pnl_str}].")
                    await self.close_position(symbol, pnl_str=current_pnl_str, pnl_usd_str=current_pnl_usd_str, notes="SL")
                    continue
                # Lógica de Trailing Stop (TS)
                if max_pnl >= ts_activation:
                    # Toma ganancias cuando cae desde el máximo
                    if (max_pnl - current_pnl_pct) >= ts_distance:
                        print(f"📈  TRAILING STOP ACTIVADO: {symbol} [{current_pnl_str}]")
                        await self.close_position(symbol, pnl_str=current_pnl_str, pnl_usd_str=current_pnl_usd_str, notes=f"TS")
        except Exception as e:
            print(f"⚠️  Error gestionando posiciones abiertas: {e}")
        return open_positions

    # FUNCTION - Cierra una posición
    async def close_position(self, symbol, pnl_str="", pnl_usd_str="", notes=""):
        try:
            # Se manda la orden de cierre a la API de Alpaca
            await asyncio.to_thread(self.account.trading_client.close_position, symbol_or_asset_id=symbol)
            # Se registra la orden en el archivo CSV
            self.log_trade(symbol, "CLOSE", "ALL", "N/A", pnl=pnl_str, pnl_usd=pnl_usd_str, notes=notes)
            print(f"✅  Posición de {symbol} cerrada exitosamente.")
            # Se elimina el símbolo del diccionario de máximos históricos
            if symbol in self.highest_pnl:
                del self.highest_pnl[symbol]
        except Exception as e:
            print(f"❌  Error cerrando posición de {symbol}: {e}")

    # FUNCTION - Analiza acciones individuales
    async def analyze_single_stock(self, symbol, open_symbols):
        # Filtro de sobreexposición
        if symbol in open_symbols:
            print(f"🔒  {symbol} ya tiene una posición abierta. Omitiendo análisis.")
            return
        # Se obtiene la cotización de la acción
        quote = await asyncio.to_thread(self.monitor.get_quote, symbol)
        # Filtro de spread
        if not quote or quote['spread'] > 0.05:
            print(f"➡️   Omitiendo {symbol}: Spread muy alto.")
            return
        # Se obtienen los datos históricos de la acción
        df = await asyncio.to_thread(self.monitor.get_historical_bars, symbol, timeframe=self.timeframe)
        # Verificamos que tengamos datos suficientes (al menos 20 velas para el promedio)
        if df.empty or len(df) < 20:
            return
        # STRATEGY ROUTER
        # Calculamos el volumen de la vela actual contra su promedio histórico
        current_volume = df['volume'].iloc[-2]
        avg_volume = df['volume'].rolling(window=20).mean().iloc[-2]
        # Evita división por cero en mercados muertos
        if avg_volume == 0 or pd.isna(avg_volume):
            return
        rvol = current_volume / avg_volume
        total_result = 0
        active_strategy = "Ninguna"
        # Volumen alto - Momentum
        if rvol >= 1.5:
            momentum_signal = self.momentum_strats[symbol].generate_signal(df)
            total_result = momentum_signal['signal'] * momentum_signal['conviction']
            active_strategy = "Momentum"
        # Volumen bajo - VWAP
        elif rvol < 1.0:
            vwap_signal = self.vwap_strats[symbol].generate_signal(df)
            total_result = vwap_signal['signal'] * vwap_signal['conviction']
            active_strategy = "VWAP"
        # Volumen normal - No operar
        else:
            return
        # Imprime el veredicto solo si es distinto a 0
        if total_result != 0:
            print("\n" + "-"*50)
            print(f"⚖️   Veredicto {symbol} | RVOL: {rvol:.2f}x")
            print(f"⚖️   Estrategia Activa: {active_strategy}")
            print(f"⚖️   Puntaje: {total_result}")
            print("-"*50 + "\n")
        # Ejecuta la orden si el puntaje es suficiente
        if total_result >= self.min_conviction:
            await self.execute_order(symbol, OrderSide.BUY, total_result, notes=active_strategy)
        # Venta comentada por ahora (requiere operar con acciones completas en Alpaca para hacer shorting real)
        # elif total_result <= -self.min_conviction:
        #     await self.execute_order(symbol, OrderSide.SELL, total_result, notes=active_strategy)

    # FUNCTION - Analiza pares para arbitraje estadístico
    async def analyze_pairs(self, pair, open_symbols):
        sym1, sym2 = pair
        print(f"🔗  Analizando Par Arbitraje: {sym1} - {sym2}")
        # Filtro de sobreexposición cruzado
        if sym1 in open_symbols or sym2 in open_symbols:
            print(f"🔒  El par {sym1}-{sym2} tiene posiciones abiertas. Omitiendo análisis.")
            return
        # Obtiene los DataFrames de ambos activos
        df1, df2 = await asyncio.gather(
            asyncio.to_thread(self.monitor.get_historical_bars, sym1, timeframe=self.timeframe),
            asyncio.to_thread(self.monitor.get_historical_bars, sym2, timeframe=self.timeframe)
        )
        if df1.empty or df2.empty: return
        # Generación de señales
        arb_signal = self.arbitrage_strats[f"{sym1}_{sym2}"].generate_signal(df1, df2)
        result = arb_signal['signal'] * arb_signal['conviction']
        # Ejecuta la orden de compra
        if result >= self.min_conviction:
            print(f"💡  Oportunidad de Arbitraje: Comprar {sym1}, Vender en corto {sym2}")
            await self.execute_order(sym1, OrderSide.BUY, result, notes=f"Arbitraje {sym1}vs{sym2}")
            await self.execute_order(sym2, OrderSide.SELL, result, notes=f"Arbitraje {sym2}vs{sym1}")
        # Ejecuta la orden de venta
        elif result <= -self.min_conviction:
            print(f"💡  Oportunidad de Arbitraje: Vender en corto {sym1}, Comprar {sym2}")
            await self.execute_order(sym1, OrderSide.SELL, result, notes=f"Arbitraje {sym1}vs{sym2}")
            await self.execute_order(sym2, OrderSide.BUY, result, notes=f"Arbitraje {sym2}vs{sym1}")

    # FUNCTION - Ciclo principal
    async def run_cycle(self):
        print("\n" + "="*50)
        print(f"\n🚀  INICIANDO CICLO DE MERCADO [{time.strftime('%X')}]\n")
        # Gestiona el límite de posiciones abiertas
        open_positions = 0
        max_open_positions = self.config['trading']['max_open_positions']
        for attempt in range(3):
            try:
                # Verifica si el mercado está abierto
                clock = await asyncio.to_thread(self.account.trading_client.get_clock)
                if not clock.is_open:
                    print("\n😴  El mercado está cerrado.")
                    # Calcula los segundos exactos hasta la próxima campana de apertura
                    time_to_open = clock.next_open - clock.timestamp
                    sleep_seconds = time_to_open.total_seconds()
                    # Buffer de 60 segundos para asegurar que el mercado abrió bien
                    sleep_seconds += 60 
                    horas = int(sleep_seconds // 3600)
                    minutos = int((sleep_seconds % 3600) // 60)
                    print(f"⏳  El bot está en reposo. Despertando en {horas} horas y {minutos} minutos...\n")
                    # Pausa la ejecución asíncrona exactamente hasta que el mercado abra
                    await asyncio.sleep(sleep_seconds)
                    print("\n🔔  ¡El mercado ha abierto! Retomando operaciones...\n")
                    return
                else:
                    print("\n🐎🐎🐎  Mercado abierto. ¡Manos a la obra!\n")
                # Gestiona las posiciones abiertas para riesgo
                open_positions = await self.manage_open_positions()
                # Obtiene las posiciones abiertas para sobreexposición
                try:
                    pos_data = await asyncio.to_thread(self.account.trading_client.get_all_positions)
                    open_symbols = [pos.symbol for pos in pos_data]
                except Exception as e:
                    print(f"⚠️  No se pudieron obtener las posiciones para filtrar: {e}")
                    open_symbols = []
                # Si se alcanza el límite de posiciones abiertas, se pausa el análisis de nuevas oportunidades
                if open_positions >= max_open_positions:
                    print(f"⚠️  Se alcanzó el límite de {max_open_positions} posiciones abiertas.")
                    print(f"⏳  El bot se concentrará en gestionar las posiciones abiertas.\n")
                    break
                # Itera sobre los símbolos y ejecuta el análisis individual
                stock_task = [self.analyze_single_stock(sym, open_symbols) for sym in self.symbols]
                # Itera sobre los pares y ejecuta el análisis de arbitraje
                # Arbitraje comentado por ahora (requiere operar con acciones completas)
                # pair_task = [self.analyze_pairs(pair, open_symbols) for pair in self.pairs]
                # Ejecuta todas las tareas de forma asíncrona
                await asyncio.gather(*stock_task)
                break
            except Exception as e:
                wait = 2 ** attempt * 30
                print(f"⚠️  Error en el ciclo: {e}")
                print(f"⏳  Reintentando en {wait} segundos...")
                await asyncio.sleep(wait)
        print(f"\n🏁  CICLO TERMINADO [{time.strftime('%X')}]")
        print("\n" + "="*50)

# FUNCTION - Recibe los argumentos de la terminal
def parse_args():
    parser = argparse.ArgumentParser(description="Stocks Trading Bot")
    parser.add_argument('-f', '--config-file', type=str, default="config.json", help='Path to the configuration file')
    parser.add_argument('-o', '--csv-file', type=str, default="stocks_log.csv", help='Path to the CSV file')
    parser.add_argument('-d', '--debug', action='store_true', help='Enable debug mode')
    return parser.parse_args()

# FUNCTION - Main
async def main():
    bot = Orquestador(config_path="config.json")
    bot.account.account_details()
    # Bucle principal infinito
    while True:
        await bot.run_cycle()
        # Espera la siguiente vela
        await asyncio.sleep(bot.sleep_interval)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n⛔  Bot detenido manualmente.")

# Esta parte está destinada a registrar cambios
# para activar el job de GitHub Actions
# --> #