import asyncio
import time
import json
import csv
import os
from datetime import datetime
from account import Account
from monitor import Monitor
# Importa la estrategia de Momentum
from strategies.momentum_breakout import MomentumBreakout

class CryptoOrchestrator:
    # FUNCTION - Inicializa el orquestador
    def __init__(self, config_path="config.json"):
        # Se carga la configuración completa desde el JSON
        self.config = self.load_config(config_path)
        self.symbols = self.config['trading']['symbols']
        self.min_conviction = self.config['trading']['min_conviction_to_trade']
        self.sleep_interval = self.config['trading']['sleep_interval_seconds']
        self.timeframe = self.config['trading']['timeframe']
        # Se inicializan las conexiones
        self.account = Account()
        # Se pasa el ID del exchange y las keys al monitor
        self.monitor = Monitor('bybit', self.account.api_key, self.account.secret_key, self.account.testnet)
        # Se extraen los parámetros de Momentum
        params_mom = self.config['strategy_parameters']['momentum']
        # Diccionario en memoria para rastrear el punto máximo de ganancia
        self.highest_pnl = {}
        # Se instancian las estrategias
        self.momentum_strats = {
            sym: MomentumBreakout(sym, lookback=params_mom['lookback'], vol_multiplier=params_mom['vol_multiplier']) 
            for sym in self.symbols
        }
        # Se prepara el archivo CSV
        self.csv_file = "crypto_log.csv"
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
                writer.writerow(["Timestamp", "Symbol", "Side", "Quantity", "Strategy_Score", "PnL_Pct", "PnL_USD", "Notes"])

    # FUNCTION - Registra la operación
    def log_trade(self, symbol, side, qty, score, pnl="", pnl_usd="", notes=""):
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        try:
            with open(self.csv_file, mode='a', newline='') as file:
                writer = csv.writer(file)
                writer.writerow([timestamp, symbol, side, qty, score, pnl, pnl_usd, notes])
        except Exception as e:
            print(f"⚠️  Error escribiendo en log: {e}")

    # FUNCTION - Ejecuta la orden
    def execute_order(self, symbol, side, score, notes=""):
        # Obtiene el monto base del JSON (en USDT)
        base_amount_usdt = self.config['trading']['position_sizing']['base_amount_usd']
        # Obtiene el monto máximo del JSON (en USD)
        max_amount = self.config['trading']['position_sizing']['max_amount_usd']
        # Calcula la inversión dinámica basada en la convicción
        investment_amount = round(base_amount * (abs(score) / self.min_conviction), 2)
        # Limita la inversión al monto máximo
        if investment_amount > max_amount:
            investment_amount = max_amount
        # Envía la orden a la API de Bybit
        try:
            # Se calcula la cantidad del activo a comprar
            ticker = self.account.exchange.fetch_ticker(symbol)
            current_price = ticker['last']
            quantity = investment_amount / current_price
            # Verifica cantidad de decimales permitidos para esa moneda
            market = self.account.exchange.market(symbol)
            amount_precision = market['precision']['amount']
            # Formatea la cantidad según los decimales permitidos
            formatted_qty = self.account.exchange.amount_to_precision(symbol, quantity)
            # Envía la orden a Bybit vía CCXT
            print(f"🚀  ENVIANDO ORDEN: {side} {formatted_qty} de {symbol} (${investment_amount} USDT) (Score: {score})")
            order = self.account.exchange.create_market_order(symbol, side, formatted_qty)
            # Guarda el registro
            self.log_trade(symbol, side.upper(), formatted_qty, score, notes=notes)
            print("✅  Orden registrada en crypto_log.csv")
        except Exception as e:
            print(f"❌  Error ejecutando orden para {symbol}: {e}")

    # FUNCTION - Gestión de Riesgo (TS/SL)
    async def manage_open_positions(self):
        try:
            # Obtiene todas las posiciones de futuros
            positions = await asyncio.to_thread(self.account.exchange.fetch_positions)
            open_positions = len(positions)
            # Filtra para obtener solo posiciones abiertas (donde contracts > 0)
            open_positions = [p for p in positions if float(p['contracts']) > 0]
            # Obtiene los límites de riesgo del JSON
            sl_limit = self.config['risk_management']['stop_loss_pct']
            ts_activation = self.config['risk_management']['trailing_activation_pct']
            ts_distance = self.config['risk_management']['trailing_distance_pct']
            # Limpia de la memoria los símbolos que ya no están en el portafolio
            pos_symbols = [p['symbol'] for p in open_positions]
            self.highest_pnl = {sym: val for sym, val in self.highest_pnl.items() if sym in pos_symbols}
            # Itera sobre las posiciones abiertas
            for position in open_positions:
                symbol = position['symbol']
                current_pnl_usd = float(position.get('unrealizedPnl') or 0.0)
                current_pnl_pct = float(position.get('percentage') or 0.0) / 100
                current_pnl_str = f"{current_pnl_pct*100:.2f}%"
                current_pnl_usd_str = f"${current_pnl_usd:.2f}"
                # Side de la posición ('LONG' o 'SHORT')
                pos_side = position['side']
                qty = position['contracts']
                # Actualiza el máximo histórico de ganancia
                if symbol not in self.highest_pnl:
                    self.highest_pnl[symbol] = current_pnl_pct
                elif current_pnl_pct > self.highest_pnl[symbol]:
                    self.highest_pnl[symbol] = current_pnl_pct
                max_pnl = self.highest_pnl[symbol]
                # Lógica de Stop Loss (SL)
                if current_pnl_pct <= sl_limit:
                    print(f"🛡️   STOP LOSS ACTIVADO: {symbol} [{current_pnl_str}].")
                    await self.close_position(symbol, pos_side, qty, pnl_str=current_pnl_str, pnl_usd_str=current_pnl_usd_str, notes="SL")
                    continue
                # Lógica de Trailing Stop (TS)
                if max_pnl >= ts_activation:
                    if (max_pnl - current_pnl_pct) >= ts_distance:
                        print(f"📈  TRAILING STOP ACTIVADO: {symbol} [{current_pnl_str}]")
                        await self.close_position(symbol, pos_side, qty, pnl_str=current_pnl_str, pnl_usd_str=current_pnl_usd_str, notes="TS")
        except Exception as e:
            print(f"⚠️   Error gestionando posiciones abiertas: {e}")
        return open_positions

    # FUNCTION - Cierra una posición
    async def close_position(self, symbol, current_side, qty, pnl_str="", pnl_usd_str="", notes=""):
        try:
            # Para cerrar una posición, se hace una orden contraria (reduce-only)
            close_side = 'sell' if current_side == 'long' else 'buy'
            # Se asegura que sea un cierre y no una nueva posición
            params = {'reduceOnly': True}
            await asyncio.to_thread(self.account.exchange.create_market_order, symbol, close_side, qty, params=params)
            # Se registra la orden en el archivo CSV
            self.log_trade(symbol, "CLOSE", qty, "N/A", pnl=pnl_str, pnl_usd=pnl_usd_str, notes=notes)
            print(f"✅  Posición de {symbol} cerrada exitosamente.")
            # Se elimina el símbolo del diccionario de máximos históricos
            if symbol in self.highest_pnl:
                del self.highest_pnl[symbol]
        except Exception as e:
            print(f"❌  Error cerrando posición de {symbol}: {e}")

    # FUNCTION - Analiza criptomonedas individuales
    async def analyze_single_crypto(self, symbol, open_symbols):
        # Filtro de sobreexposición
        if symbol in open_symbols:
            print(f"🔒  {symbol} ya tiene una posición abierta. Omitiendo análisis.")
            return
        # Se obtiene la cotización
        df = await asyncio.to_thread(self.monitor.get_historical_bars, symbol, timeframe=self.timeframe)
        if df.empty: return
        # Generación de señal de Momentum
        momentum_signal = self.momentum_strats[symbol].generate_signal(df)
        total_result = momentum_signal['signal'] * momentum_signal['conviction']
        # Imprime el veredicto solo si es distinto a 0
        if total_result != 0:
            print("\n" + "-"*50)
            print(f"⚖️   Veredicto {symbol}")
            print(f"⚖️   Momentum: {total_result}")
            print("-"*50 + "\n")
        # Ejecución LONG
        if total_result >= self.min_conviction:
            self.execute_order(symbol, 'buy', total_result, notes="Momentum Long")
        # Ejecución SHORT
        elif total_result <= -self.min_conviction:
            self.execute_order(symbol, 'sell', total_result, notes="Momentum Short")

    # FUNCTION - Ciclo principal
    async def run_cycle(self):
        print("\n" + "="*50)
        print(f"\n🚀  INICIANDO CICLO DE MERCADO CRIPTO [{time.strftime('%X')}]\n")
        # Gestiona el límite de posiciones abiertas
        open_positions = 0
        max_open_positions = 10
        for attempt in range(3):
            try:
                # Gestiona las posiciones abiertas para riesgo
                open_positions = await self.manage_open_positions()
                # Obtiene las posiciones abiertas para sobreexposición
                try:
                    positions = await asyncio.to_thread(self.account.exchange.fetch_positions)
                    open_symbols = [p['symbol'] for p in positions if float(p['contracts']) > 0]
                except Exception as e:
                    print(f"⚠️  No se pudieron obtener las posiciones: {e}")
                    open_symbols = []
                # Si se alcanza el límite de posiciones abiertas, se pausa el análisis de nuevas oportunidades
                if open_positions >= max_open_positions:
                    print(f"⚠️  Se alcanzó el límite de {max_open_positions} posiciones abiertas.")
                    print(f"⏳  El bot se concentrará en gestionar las posiciones abiertas.\n")
                    continue
                # Itera sobre los símbolos y ejecuta el análisis individual
                for sym in self.symbols:
                    await self.analyze_single_crypto(sym, open_symbols)
                    if self.account.testnet:
                        await asyncio.sleep(0.1)
                break
            except Exception as e:
                wait = 2 ** attempt * 30
                print(f"⚠️  Error en el ciclo: {e}")
                print(f"⏳  Reintentando en {wait} segundos...")
                await asyncio.sleep(wait)
        print(f"\n🏁  CICLO TERMINADO [{time.strftime('%X')}]")
        print("\n" + "="*50)

# FUNCTION - Main
async def main():
    bot = CryptoOrchestrator(config_path="config.json")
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
