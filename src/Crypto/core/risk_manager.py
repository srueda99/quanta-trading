class RiskManager:
    """
    Hace toda la gestión de riesgo del Bot, como el Stop Loss y el Trailing Stop.
    Determina el monto de cada operación según el capital disponible y el máximo a perder.
    """
    # FUNCTION - De inicio para obtener los parámetros del JSON
    def __init__(self, config):
        self.risk_pct = config['trading']['position_sizing']['risk_pct_per_trade']
        self.sl_atr_multiplier_momentum = config['risk_management']['sl_atr_multiplier_momentum']
        self.sl_atr_multiplier_bollinger = config['risk_management']['sl_atr_multiplier_bollinger']
        self.ts_activation_bollinger = config['risk_management']['trailing_activation_pct_bollinger']
        self.ts_distance_bollinger = config['risk_management']['trailing_distance_pct_bollinger']
        self.ts_activation_momentum = config['risk_management']['trailing_activation_pct_momentum']
        self.ts_distance_momentum = config['risk_management']['trailing_distance_pct_momentum']

    # FUNCTION - Calcula el SL y la cantidad de la posición
    def calculate_entry_params(self, side, current_price, atr, available_capital, conviction=5, trade_regime="MOMENTUM"):
        # Si no hay capital, no hace cálculos
        if available_capital <= 0 or atr <= 0 or current_price <= 0:
            return 0, current_price, 0, 0, 0
        # Si la convicción es 5, arriesga el 50% del máximo a perder, si es 9 arriesga el 90%
        conviction_scalar = min(max(abs(conviction), 1), 10) / 10.0
        risk_usd = available_capital * self.risk_pct * conviction_scalar
        # Define el SL basado en el ATR y el multiplicador definido en el JSON
        # Ej: El precio se mueve en promedio $0.5 en cada vela (ATR) y el multiplicador es 2, entonces el SL será de $1.
        if trade_regime == "MOMENTUM":
            sl_distance = atr * self.sl_atr_multiplier_momentum
        else:
            sl_distance = atr * self.sl_atr_multiplier_bollinger
        if sl_distance <= 0:
            return 0, current_price, 0, 0, 0
        # Define el precio en el cual se pondrá el SL
        if side.lower() == 'buy':
            sl_price = current_price - sl_distance
        else:
            sl_price = current_price + sl_distance
        # Calcula la cantidad a comprar.
        # Ej: Si el riesgo es $10 y el SL es $1, se compran 10 unidades.
        quantity = risk_usd / sl_distance
        # Retorna los valores
        ts_activation = 0
        tp = 0
        if trade_regime == "MOMENTUM":
            ts_activation = self.ts_activation_momentum
            tp = self.ts_distance_momentum
        else:
            ts_activation = self.ts_activation_bollinger
            tp = self.ts_distance_bollinger
        return quantity, sl_price, risk_usd, ts_activation, tp

    # FUNCTION - Verifica que el notional de la posición no exceda el margen disponible
    def verify_margin(self, quantity, price, available_margin, leverage=10):
        if quantity <= 0 or price <= 0:
            return False
        # Cuánto dinero se necesita para abrir la posición
        notional = quantity * price
        required_margin = notional / leverage
        # El margen requerido no debe exceder el 90% del margen disponible
        return required_margin <= available_margin * 0.9

    # FUNCTION - Evalúa condiciones de salida (Fallback de SL y Trailing Stop)
    def evaluate_exit_conditions(self, symbol, current_pnl_pct, max_pnl_pct, side="long", entry_price=0, mark_price=0, entry_atr_distance_pct=0, trade_regime=None, debug=False):
        # Fallback del SL en caso de que el exchange no cierre la operación
        if entry_atr_distance_pct > 0:
            sl_fallback_limit = -entry_atr_distance_pct * 1.5
        else:
            sl_fallback_limit = -0.05 
        # Calcular el Drawdown real del activo
        if entry_price > 0 and mark_price > 0:
            if side.lower() in ['buy', 'long']:
                asset_pnl_pct = (mark_price - entry_price) / entry_price
            else:
                asset_pnl_pct = (entry_price - mark_price) / entry_price
            # Si el precio se aleja 1.5x del ATR, se cierra la posición
            if asset_pnl_pct <= sl_fallback_limit:
                if debug:
                    print(f"🚨  {symbol} Tocó el Stop Loss")
                return "SL_FALLBACK"
        else:
            # Fallback de emergencia usando el PnL% reportado por el exchange
            if current_pnl_pct <= sl_fallback_limit:
                if debug:
                    print(f"🚨  {symbol} Tocó el Stop Loss")
                return "SL_FALLBACK"
        # Trailing Stop MOMENTUM
        if trade_regime == "Momentum Breakout":
            if max_pnl_pct >= self.ts_activation_momentum:
                if debug:
                    print(f"💸  {symbol} Trailing Stop Activado")
                if (max_pnl_pct - current_pnl_pct) >= self.ts_distance_momentum:
                    if debug:
                        print(f"💸  {symbol} Trailing Stop Ejecutado")
                    return "TS"
            else:
                if debug:
                    print(f"🤚  PnL aún no es suficiente para activar el Trailing Stop o el Stop Loss\n")
        # Trailing Stop BOLLINGER
        if trade_regime == "Bollinger Reversion":
            if max_pnl_pct >= self.ts_activation_bollinger:
                print(f"👀  {symbol} está en zona de Trailing Stop")
                if (max_pnl_pct - current_pnl_pct) >= self.ts_distance_bollinger:
                    if debug:
                        print(f"💸  {symbol} Trailing Stop Ejecutado")
                    return "TS"
            else:
                if debug:
                    print(f"🤚  PnL aún no es suficiente para activar el Trailing Stop o el Stop Loss\n")
        return None
