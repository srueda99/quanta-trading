from datetime import datetime, timezone

class CircuitBreaker:
    """
    Detiene la apertura de nuevas posiciones cuando:
    - La pérdida diaria excede un límite (% del capital inicial del día).
    - Se acumulan N pérdidas consecutivas.
    Si se activa, el bot no abrirá nuevas posiciones hasta medianoche (UTC).
    """
    # FUNCTION - De inicio para inicializar el estado de riesgo
    def __init__(self, config, state_manager, notifier):
        # Obtiene los parámetros % y de N del JSON
        self.daily_loss_limit = config['risk_management']['daily_loss_limit_pct']
        self.max_consecutive_losses = config['risk_management']['max_consecutive_losses']
        # Inicializa el Notifier
        self.notifier = notifier
        # Inicializa el State Manager
        self.state_manager = state_manager
        # Inicializa el estado interno
        self.starting_equity = None
        self.current_equity = None
        self.consecutive_losses = 0
        self.is_tripped = False
        self.trip_reason = None
        self.trip_time = None
    
    # FUNCTION - Identifica si se alcanzó el límite de pérdida en capital
    async def update_equity(self, current_equity):
        # Actualiza el capital disponible
        self.current_equity = current_equity
        # Si es el primer ciclo del día, establece el capital inicial
        if self.starting_equity is None:
            self.starting_equity = current_equity
            return
        # Si el capital inicial es 0, no hace nada
        if self.starting_equity <= 0:
            return 
        # Calcula drawdown diario (capital actual - capital inicial) / capital inicial
        daily_drawdown = (self.current_equity - self.starting_equity) / self.starting_equity
        # Si el drawdown diario es mayor al límite, activa el circuit breaker
        if daily_drawdown <= -self.daily_loss_limit:
            if self.is_tripped == False:
                self.notifier.circuit_breaker_alert(status="ENABLED", reason=f"Pérdida diaria alcanzada ({daily_drawdown*100:.2f}%)")
            self.is_tripped = True
            await self.state_manager.activate_circuit_breaker(True)
            self.trip_reason = f"Pérdida diaria: {daily_drawdown*100:.2f}% (límite: {self.daily_loss_limit*100:.1f}%)"
            self.trip_time = datetime.now(timezone.utc)
            print(f"🛟  CIRCUIT BREAKER ACTIVADO")
    
    # FUNCTION - Identifica si se alcanzó el límite de operaciones perdidas
    async def record_trade_result(self, pnl_usd):
        # Si el trade fue perdedor
        if pnl_usd < -0.01:
            self.consecutive_losses += 1
            if self.consecutive_losses >= self.max_consecutive_losses:
                if self.is_tripped == False:
                    self.notifier.circuit_breaker_alert(status="ENABLED", reason=f"Se alcanzaron {self.consecutive_losses} pérdidas consecutivas")
                self.is_tripped = True
                await self.state_manager.activate_circuit_breaker(True)
                self.trip_reason = f"Se alcanzaron {self.consecutive_losses} pérdidas consecutivas (límite: {self.max_consecutive_losses})"
                self.trip_time = datetime.now(timezone.utc)
                print(f"🛟  CIRCUIT BREAKER ACTIVADO")
        else:
            # Un trade ganador resetea el contador
            self.consecutive_losses = 0

    # FUNCTION - Identifica si es viernes por la tarde y activa el Circuit Breaker
    async def is_friday_afternoon(self):
        now = datetime.now(timezone.utc)
        if now.weekday() == 4 and now.hour >= 19:
            if self.is_tripped == False:
                self.notifier.circuit_breaker_alert(status="ENABLED", reason=f"Bot entrando en modo reposo de fin de semana")
            self.is_tripped = True
            await self.state_manager.activate_circuit_breaker(True)
            self.trip_reason = "Viernes por la tarde"
            self.trip_time = now
            print(f"🛟  CIRCUIT BREAKER ACTIVADO")
        
    # FUNCTION - Identifica si se puede operar
    def can_trade(self):
        return not self.is_tripped

    # FUNCTION - Revisa si el tiempo de castigo ya expiró para reiniciar el sistema
    async def check_reset_timer(self):
        # Sincronización proactiva con Redis en cada ciclo
        cb_active = await self.state_manager.circuit_breaker_active
        if cb_active:
            self.is_tripped = True
            if self.trip_reason is None:
                self.trip_reason = "Restaurado desde Redis"
        else:
            self.is_tripped = False
            self.trip_reason = None
        # Si no está activo, no hay nada que calcular
        if not self.is_tripped:
            return
        # Se obtiene el tiempo de desbloqueo desde el State Manager
        disabling_time = await self.state_manager.circuit_breaker_disabling_at
        if disabling_time:
            now = datetime.now(timezone.utc)
            # Si ya pasó la hora de desbloqueo, se reinicia el sistema
            if now >= disabling_time:
                self.starting_equity = None
                self.current_equity = None
                self.consecutive_losses = 0
                self.is_tripped = False
                self.trip_reason = None
                self.trip_time = None
                # Se desactiva el Circuit Breaker desde el State Manager
                await self.state_manager.activate_circuit_breaker(False)
                self.notifier.circuit_breaker_alert(status="DISABLED", reason=f"Tiempo de bloqueo completado.")
                print("♻️  CIRCUIT BREAKER DESACTIVADO")
    
    # FUNCTION - Obtiene el estado actual del circuit breaker
    async def get_status(self):
        return {
            "tripped": self.is_tripped,
            "reason": self.trip_reason,
            "consecutive_losses": self.consecutive_losses,
            "starting_equity": self.starting_equity,
            "current_equity": self.current_equity,
            "daily_pnl_pct": ((self.current_equity - self.starting_equity) / self.starting_equity * 100 
                             if self.starting_equity and self.current_equity else 0)
        }
