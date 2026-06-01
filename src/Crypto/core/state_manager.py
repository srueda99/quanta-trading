import json
import random
import string
from datetime import datetime, timedelta, timezone
import redis.asyncio as aioredis

class StateManager:
    """
    Mantiene el estado del bot utilizando Redis de forma asíncrona.
    Maneja las posiciones abiertas, PnL máximo, cooldowns y circuit breaker.
    """
    # Prefijos del Key-Space en Redis
    PREFIX_POS = "quanta:position:"
    PREFIX_PNL = "quanta:highest_pnl:"
    PREFIX_COOL = "quanta:cooldown:"
    PREFIX_EXP = "quanta:exposure:"
    KEY_CB = "quanta:circuit_breaker"
    KEY_SNAPSHOT_ID = "quanta:snapshot_id:"

    # FUNCTION - De inicio para obtener los parámetros del JSON e inicializar el estado
    def __init__(self, config):
        self.cooldown_minutes = config['trading']['cooldown_minutes']
        self.circuit_breaker_reset_hours = config['trading']['circuit_breaker_reset_hours']
        # Conexión al servicio de Redis
        redis_url = config['trading'].get('redis_url', 'redis://localhost:6379/0')
        self.redis = aioredis.from_url(redis_url, decode_responses=True)

    # PROPERTY - Devuelve el estado actual del Circuit Breaker
    @property
    async def circuit_breaker_active(self) -> bool:
        val = await self.redis.hget(self.KEY_CB, "active")
        return val == "True"

    # PROPERTY - Devuelve el tiempo de activación del Circuit Breaker
    @property
    async def circuit_breaker_enabled_at(self):
        val = await self.redis.hget(self.KEY_CB, "enabled_at")
        return datetime.fromisoformat(val) if val else None

    # PROPERTY - Devuelve el tiempo de desactivación del Circuit Breaker
    @property
    async def circuit_breaker_disabling_at(self):
        val = await self.redis.hget(self.KEY_CB, "disabling_at")
        return datetime.fromisoformat(val) if val else None

    # FUNCTION - Verifica conexión con reintento profesional
    async def verify_redis_connection(self):
        import asyncio
        retries = 3
        for i in range(retries):
            try:
                await self.redis.ping()
                print("✅  Conexión exitosa con Redis")
                return True
            except Exception as e:
                print(f"⚠️   Intento {i+1} fallido: Redis no responde. Reintentando...")
                await asyncio.sleep(2)
        print("❌  Error crítico: No se pudo conectar a Redis tras 3 intentos.")
        return False

    # FUNCTION - Decide si tomar la foto y retorna el ID correspondiente
    async def prepare_snapshot(self) -> tuple[bool, str]:
        # Verifica si ya existe un ID de snapshot activo
        async for key in self.redis.scan_iter(match=f"{self.KEY_SNAPSHOT_ID}*"):
            snapshot_id = key.replace(self.KEY_SNAPSHOT_ID, "")
            return False, snapshot_id
        # Genera un nuevo ID
        new_id = self.generate_alphanumeric(12)
        # Calcula el tiempo del próximo cierre de vela
        now = datetime.now(timezone.utc)
        minutes_to_next = 15 - (now.minute % 15)
        next_candle_time = now.replace(minute=0, second=0, microsecond=0) + timedelta(minutes=now.minute + minutes_to_next)
        ttl_seconds = int((next_candle_time - now).total_seconds())
        ttl_seconds = max(ttl_seconds, 10)
        # Crea la nueva llave con el TTL adecuado
        new_key = f"{self.KEY_SNAPSHOT_ID}{new_id}"
        await self.redis.setex(new_key, ttl_seconds, "True")
        return True, new_id
    
    # FUNCTION - Devuelve todas las posiciones abiertas
    async def get_all_open_positions(self):
        open_positions = {}
        async for key in self.redis.scan_iter(match=f"{self.PREFIX_POS}*"):
            symbol = key.replace(self.PREFIX_POS, "")
            sym_data = await self.redis.get(key)
            if sym_data:
                open_positions[symbol] = json.loads(sym_data)
        return open_positions
    
    # FUNCTION - Devuelve todos los símbolos en cooldown
    async def get_all_cooldowns(self):
        cooldowns = []
        async for key in self.redis.scan_iter(match=f"{self.PREFIX_COOL}*"):
            symbol = key.replace(self.PREFIX_COOL, "")
            cooldowns.append(symbol)
        return cooldowns

    # FUNCTION - Verifica si ya hay una posición activa para este símbolo
    async def has_open_position(self, symbol):
        return await self.redis.exists(f"{self.PREFIX_POS}{symbol}") > 0

    # FUNCTION - Registra una nueva posición abierta
    async def register_trade(self, trade_id, symbol, side, entry_price, quantity, strategy, entry_atr_distance_pct=0.0, sl_price=0.0):
        key = f"{self.PREFIX_POS}{symbol}"
        trade_data = {
            'trade_id': trade_id,
            'side': side,
            'entry_price': entry_price,
            'quantity': quantity,
            'strategy': strategy,
            'entry_atr_distance_pct': entry_atr_distance_pct,
            'sl_price': sl_price,
            'opened_at': datetime.now(timezone.utc).isoformat()
        }
        # Se guarda el JSON de datos en el Key de la moneda
        await self.redis.set(key, json.dumps(trade_data))
        print(f"📝  Posición registrada en Redis: {symbol} {side.upper()} | Entry: {entry_price}")
    
    # FUNCTION - Retorna la distancia en % entre el precio de entrada y el SL calculado al entrar
    async def get_entry_atr_distance_pct(self, symbol):
        key = f"{self.PREFIX_POS}{symbol}"
        sym_data = await self.redis.get(key)
        if sym_data:
            return json.loads(sym_data).get('entry_atr_distance_pct', 0.0)
        return 0.0

    # FUNCTION - Remueve una posición del estado
    async def close_position(self, symbol, trigger_cooldown=False):
        await self.redis.delete(f"{self.PREFIX_POS}{symbol}")
        await self.redis.delete(f"{self.PREFIX_PNL}{symbol}")
        if trigger_cooldown:
            await self.trigger_cooldown(symbol)

    # FUNCTION - Actualiza el PnL máximo
    async def update_highest_pnl(self, symbol, current_pnl_pct):
        key = f"{self.PREFIX_PNL}{symbol}"
        val = await self.redis.get(key)
        highest = float(val) if val else 0.0
        if current_pnl_pct > highest:
            highest = current_pnl_pct
            await self.redis.set(key, str(highest))
        return highest

    # FUNCTION - Activa el cooldown para un símbolo usando el TTL de Redis
    async def trigger_cooldown(self, symbol):
        key = f"{self.PREFIX_COOL}{symbol}"
        ttl_seconds = int(self.cooldown_minutes * 60)
        await self.redis.setex(key, ttl_seconds, "True")
        unlock_time = datetime.now(timezone.utc) + timedelta(minutes=self.cooldown_minutes)
        print(f"🥶  COOLDOWN: {symbol} bloqueado por {self.cooldown_minutes}m hasta {unlock_time.strftime('%H:%M:%S')} UTC")

    # FUNCTION - Verifica si el símbolo puede operar
    async def is_on_cooldown(self, symbol):
        key = f"{self.PREFIX_COOL}{symbol}"
        return await self.redis.exists(key) > 0

    # FUNCTION - Bloquea los trades por 15 minutos si ya hay uno con la misma estrategia y dirección
    async def register_candle_exposure(self, strategy: str, direction: str):
        key = f"{self.PREFIX_EXP}{strategy.upper()}:{direction.upper()}"
        ttl_seconds = 15 * 60
        await self.redis.setex(key, ttl_seconds, "True")
        print(f"🔒  Bloqueo para {strategy} {direction} activado por 15m.")

    # FUNCTION - Verifica si ya existe un bloqueo activo en Redis para esta combinación
    async def has_candle_exposure(self, strategy: str, direction: str) -> bool:
        key = f"{self.PREFIX_EXP}{strategy.upper()}:{direction.upper()}"
        return await self.redis.exists(key) > 0

    # FUNCTION - Activa y desactiva el Circuit Breaker
    async def activate_circuit_breaker(self, value: bool):
        if value:
            enabled_at = datetime.now(timezone.utc)
            disabling_at = enabled_at + timedelta(hours=self.circuit_breaker_reset_hours)
            await self.redis.hset(self.KEY_CB, mapping={
                "active": "True",
                "enabled_at": enabled_at.isoformat(),
                "disabling_at": disabling_at.isoformat()
            })
        else:
            await self.redis.hset(self.KEY_CB, mapping={
                "active": "False",
                "enabled_at": "",
                "disabling_at": ""
            })

    # FUNCTION - Limpia los cooldowns activos
    async def clean_cooldowns(self):
        keys = await self.redis.keys(f"{self.PREFIX_COOL}*")
        if keys:
            await self.redis.delete(*keys)

    # FUNCTION - Genera un código alfanumérico aleatorio
    def generate_alphanumeric(self, length):
        characters = string.ascii_letters + string.digits
        return ''.join(random.choices(characters, k=length)).upper()
