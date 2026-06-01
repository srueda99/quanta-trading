import asyncpg
import os
from datetime import datetime, timezone
from dotenv import load_dotenv

class DatabaseManager:
    """
    Maneja la persistencia asíncrona hacia PostgreSQL (Neon).
    Utiliza Connection Pooling para latencia cero.
    """
    def __init__(self):
        # Se cargan credenciales al instanciar la clase
        load_dotenv()
        self.dsn = os.getenv("DB_CONNECTION_STRING")
        self.pool = None

    # FUNCTION - Inicializa el pool de conexiones
    async def connect(self):
        try:
            # Crea un pool de 5 a 10 conexiones persistentes
            self.pool = await asyncpg.create_pool(dsn=self.dsn, min_size=5, max_size=10)
            print("🗄️  Conexión exitosa a PostgreSQL")
        except Exception as e:
            print(f"❌  Error crítico conectando a la base de datos: {e}")
            raise e

    # FUNCTION - Cierra el pool de conexión
    async def close(self):
        if self.pool:
            await self.pool.close()
            print("🗄️  Conexión con la base de datos cerrada.")

    # FUNCTION - Registra la apertura de una operación
    async def log_trade_entry(self, trade_id, snapshot_id, symbol, strategy, strategy_score, side, entry_time, entry_price, entry_usd, quantity, stop_loss, trailing_stop_act, trailing_stop_tp):
        query = """
            INSERT INTO trades (
                trade_id, snapshot_id, symbol, strategy, strategy_score, side, status,
                entry_time, day_week, entry_price, entry_usd, quantity,
                stop_loss, trailing_stop_act, trailing_stop_tp
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15)
            ON CONFLICT (trade_id) DO NOTHING;
        """
        day_week = entry_time.date().weekday()
        week = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        day_week = week[day_week]
        try:
            async with self.pool.acquire() as cxn:
                await cxn.execute(query, trade_id, snapshot_id, symbol, strategy, strategy_score, side, 'OPEN', entry_time, day_week,
                                   self._safe_round(entry_price), self._safe_round(entry_usd), self._safe_round(quantity),
                                   self._safe_round(stop_loss), self._safe_round(trailing_stop_act), self._safe_round(trailing_stop_tp))
        except Exception as e:
            print(f"❌  Error al ingresar trade {trade_id} para {symbol}: {e}")

    # FUNCTION - Registra el cierre de una operación
    async def log_trade_exit(self, trade_id, exit_result, pnl_usd, pnl_pct):
        query = """
            UPDATE trades 
            SET status = 'CLOSED',
                exit_time = $2,
                exit_result = $3,
                pnl_usd = $4,
                pnl_pct = $5,
                updated_at = $2
            WHERE trade_id = $1;
        """
        now = datetime.now(timezone.utc)
        try:
            async with self.pool.acquire() as cxn:
                await cxn.execute(query, trade_id, now, exit_result,
                                   self._safe_round(pnl_usd), self._safe_round(pnl_pct))
        except Exception as e:
            print(f"❌  Error al cerrar trade {trade_id}: {e}")

    # FUNCTION - Registra la fotografía del mercado de una moneda
    async def log_market_metrics(self, timestamp, snapshot_id, symbol, close_price, stats, regime_detected, market_score):
        query = """
            INSERT INTO market_metrics (
                timestamp, snapshot_id, symbol, day_week, close_price, rsi, rvol, adx, atr, atr_avg, ema_slope, regime_detected, market_score
            ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
            ON CONFLICT (timestamp, symbol) DO NOTHING;
        """
        day_week = timestamp.date().weekday()
        try:
            async with self.pool.acquire() as cxn:
                await cxn.execute(
                    query, timestamp, snapshot_id, symbol, day_week, self._safe_round(close_price),
                    self._safe_round(stats.get('rsi', 0)), self._safe_round(stats.get('rvol', 0)), self._safe_round(stats.get('adx', 0)), 
                    self._safe_round(stats.get('atr', 0)), self._safe_round(stats.get('atr_avg', 0)), self._safe_round(stats.get('ema200', 0)), 
                    regime_detected, market_score
                )
        except Exception as e:
            print(f"❌  Error al guardar métricas de mercado para {symbol}: {e}")

    # FUNCTION - Obtiene la rentabilidad total hasta ahora
    async def get_historic_pnl(self):
        query = """
            SELECT SUM(pnl_usd) AS usd
            FROM trades
            WHERE status = 'CLOSED';
        """
        try:
            async with self.pool.acquire() as cxn:
                return await cxn.fetch(query)
        except Exception as e:
            print(f"❌  Error consultando historial en BD: {e}")
            return []

    # FUNCTION - Obtiene la rentabilidad por estrategia
    async def get_strategy_pnl(self):
        query = """
            SELECT strategy, SUM(pnl_usd) AS usd
            FROM trades
            WHERE status = 'CLOSED'
            GROUP BY strategy;
        """
        try:
            async with self.pool.acquire() as cxn:
                return await cxn.fetch(query)
        except Exception as e:
            print(f"❌  Error consultando historial en BD: {e}")
            return []

    # FUNCTION - Obtiene la rentabilidad por side
    async def get_side_pnl(self):
        query = """
            SELECT side, SUM(pnl_usd) AS usd
            FROM trades
            WHERE status = 'CLOSED'
            GROUP BY side;
        """
        try:
            async with self.pool.acquire() as cxn:
                return await cxn.fetch(query)
        except Exception as e:
            print(f"❌  Error consultando historial en BD: {e}")
            return []

    # FUNCTION - Obtiene la rentabilidad por símbolo
    async def get_symbol_pnl(self):
        query = """
            SELECT symbol, SUM(pnl_usd) AS usd
            FROM trades
            WHERE status = 'CLOSED'
            GROUP BY symbol
            ORDER BY usd DESC;
        """
        try:
            async with self.pool.acquire() as cxn:
                return await cxn.fetch(query)
        except Exception as e:
            print(f"❌  Error consultando historial en BD: {e}")
            return []

    # FUNCTION - Obtiene la rentabilidad por día de la semana
    async def get_day_pnl(self):
        query = """
            SELECT day_week, SUM(pnl_usd) AS usd
            FROM trades
            WHERE status = 'CLOSED'
            GROUP BY day_week
            ORDER BY usd DESC;
        """
        try:
            async with self.pool.acquire() as cxn:
                return await cxn.fetch(query)
        except Exception as e:
            print(f"❌  Error consultando historial en BD: {e}")
            return []

    # FUNCTION - Auxiliar para redondear decimales
    def _safe_round(self, value, decimals=4):
        try:
            return round(float(value), decimals)
        except (ValueError, TypeError):
            return 0