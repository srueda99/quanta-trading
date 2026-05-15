import json
import os
import tempfile
from datetime import datetime, timedelta, timezone

class StateManager:
    """
    Mantiene el estado del bot, incluyendo posiciones abiertas, PnL máximo y cooldowns.
    """
    # Nombre del archivo donde se guarda el estado
    STATE_FILE = "state.json"
    # FUNCTION - De inicio para obtener los parámetros del JSON e inicializar el estado
    def __init__(self, config):
        self.cooldown_minutes = config['trading']['cooldown_minutes']
        self.circuit_breaker_reset_hours = config['trading']['circuit_breaker_reset_hours']
        # Estado en memoria
        self.open_positions = {}
        self.highest_pnl = {}
        self.active_cooldowns = {}
        self.circuit_breaker_active = False
        self.circuit_breaker_enabled_at = None
        self.circuit_breaker_disabling_at = None
        # Flag para saber si hay cambios pendientes de flush
        self._dirty = False
        # Carga el estado persistido si existe
        self._load_state()

    # FUNCTION - Carga el estado desde disco al arrancar el bot
    def _load_state(self):
        if not os.path.exists(self.STATE_FILE):
            return
        # Intenta cargar el estado desde el JSON
        try:
            with open(self.STATE_FILE, 'r') as f:
                data = json.load(f)
            self.open_positions = data.get('open_positions', {})
            self.highest_pnl = data.get('highest_pnl', {})
            raw_cooldowns = data.get('active_cooldowns', {})
            self.active_cooldowns = {
                sym: datetime.fromisoformat(ts)
                for sym, ts in raw_cooldowns.items()
            }
            # Circuit Breaker
            circuit_breaker = data.get('circuit_breaker', {})
            self.circuit_breaker_active = circuit_breaker.get('active', False)
            enabled_at_str = circuit_breaker.get('enabled_at')
            disabling_at_str = circuit_breaker.get('disabling_at')
            self.circuit_breaker_enabled_at = datetime.fromisoformat(enabled_at_str) if enabled_at_str else None
            self.circuit_breaker_disabling_at = datetime.fromisoformat(disabling_at_str) if disabling_at_str else None
            print(f"♻️   Estado restaurado: {len(self.open_positions)} posiciones, {len(self.active_cooldowns)} cooldowns, Circuit Breaker: {self.circuit_breaker_active}")
        except json.JSONDecodeError as e:
            print(f"❌  state.json corrupto. Reiniciando estado limpio. Error: {e}")
            self.open_positions = {}
            self.highest_pnl = {}
            self.active_cooldowns = {}
            self.circuit_breaker_active = False
            self.circuit_breaker_enabled_at = None
            self.circuit_breaker_disabling_at = None
        except Exception as e:
            print(f"❌  No se pudo cargar el estado anterior: {e}")

    # FUNCTION - Guarda el estado en disco
    def _save_state(self):
        try:
            data = {
                'open_positions': self.open_positions,
                'highest_pnl': self.highest_pnl,
                'active_cooldowns': {
                    sym: ts.isoformat()
                    for sym, ts in self.active_cooldowns.items()
                },
                'circuit_breaker': {
                    'active': self.circuit_breaker_active,
                    'enabled_at': self.circuit_breaker_enabled_at.isoformat() if self.circuit_breaker_enabled_at else None,
                    'disabling_at': self.circuit_breaker_disabling_at.isoformat() if self.circuit_breaker_disabling_at else None
                }
            }
            # Escritura del archivo
            try:
                with open(self.STATE_FILE, 'w') as f:
                    json.dump(data, f, indent=2)
                self._dirty = False
            except Exception as e:
                print(f"❌  Error guardando estado: {e}")
        except Exception as e:
            print(f"❌  Error guardando estado: {e}")

    # FUNCTION - Limpia la memoria y guarda en el disco
    def flush(self):
        if self._dirty:
            self._save_state()

    # FUNCTION - Verifica si ya hay una posición activa para este símbolo
    def has_open_position(self, symbol):
        return symbol in self.open_positions

    # FUNCTION - Registra una nueva posición abierta
    def register_trade(self, trade_id, symbol, side, entry_price, quantity, strategy, entry_atr_distance_pct=0.0, sl_price=0.0):
        self.open_positions[symbol] = {
            'trade_id': trade_id,
            'side': side,
            'entry_price': entry_price,
            'quantity': quantity,
            'strategy': strategy,
            'entry_atr_distance_pct': entry_atr_distance_pct,
            'sl_price': sl_price,
            'opened_at': datetime.now(timezone.utc).isoformat()
        }
        self._dirty = True
        print(f"📝  Posición registrada: {symbol} {side.upper()} | Entry: {entry_price} | Qty: {quantity}")
    
    # FUNCTION - Retorna la distancia en % entre el precio de entrada y el SL calculado al entrar
    def get_entry_atr_distance_pct(self, symbol):
        if symbol in self.open_positions:
            return self.open_positions[symbol].get('entry_atr_distance_pct', 0.0)
        return 0.0

    # FUNCTION - Remueve una posición del estado
    def close_position(self, symbol, trigger_cooldown=False):
        if symbol in self.open_positions:
            del self.open_positions[symbol]
        if symbol in self.highest_pnl:
            del self.highest_pnl[symbol]
        if trigger_cooldown:
            self.trigger_cooldown(symbol)
        self._dirty = True

    # FUNCTION - Actualiza el PnL máximo
    def update_highest_pnl(self, symbol, current_pnl_pct):
        if symbol not in self.highest_pnl or current_pnl_pct > self.highest_pnl[symbol]:
            self.highest_pnl[symbol] = current_pnl_pct
            self._dirty = True
        return self.highest_pnl.get(symbol, 0.0)

    # FUNCTION - Activa el cooldown para un símbolo
    def trigger_cooldown(self, symbol):
        unlock_time = datetime.now(timezone.utc) + timedelta(minutes=self.cooldown_minutes)
        self.active_cooldowns[symbol] = unlock_time
        self._dirty = True
        print(f"🥶  COOLDOWN: {symbol} bloqueado hasta {unlock_time.strftime('%H:%M:%S')}")

    # FUNCTION - Verifica si el símbolo puede operar
    def is_on_cooldown(self, symbol):
        if symbol in self.active_cooldowns:
            if datetime.now(timezone.utc) < self.active_cooldowns[symbol]:
                return True
            else:
                del self.active_cooldowns[symbol]
                self._dirty = True
                print(f"🔓  {symbol} liberado del Cooldown.")
        return False

    # FUNCTION - Activa y desactive el Circuit Breaker
    def activate_circuit_breaker(self, value):
        if value == True and self.circuit_breaker_active == False:
            self.circuit_breaker_active = True
            self.circuit_breaker_enabled_at = datetime.now(timezone.utc) 
            self.circuit_breaker_disabling_at = self.circuit_breaker_enabled_at + timedelta(hours=self.circuit_breaker_reset_hours)
            self._dirty = True
            self.flush()
        elif value == False and self.circuit_breaker_active == True:
            self.circuit_breaker_active = False
            self.circuit_breaker_enabled_at = None
            self.circuit_breaker_disabling_at = None
            self._dirty = True
            self.flush()