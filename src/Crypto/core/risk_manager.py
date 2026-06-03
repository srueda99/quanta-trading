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
        self.ts_multiplier_activation_bollinger = config['risk_management']['ts_activation_multiplier_bollinger']
        self.ts_multiplier_distance_bollinger = config['risk_management']['ts_distance_multiplier_bollinger']
        self.ts_multiplier_activation_momentum = config['risk_management']['ts_activation_multiplier_momentum']
        self.ts_multiplier_distance_momentum = config['risk_management']['ts_distance_multiplier_momentum']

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
            ts_activation = self.ts_multiplier_activation_momentum * (atr / current_price)
            tp = self.ts_multiplier_distance_momentum * (atr / current_price)
        else:
            ts_activation = self.ts_multiplier_activation_bollinger * (atr / current_price)
            tp = self.ts_multiplier_distance_bollinger * (atr / current_price)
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
                return "SL"
        else:
            # Fallback de emergencia usando el PnL% reportado por el exchange
            if current_pnl_pct <= sl_fallback_limit:
                if debug:
                    print(f"🚨  {symbol} Tocó el Stop Loss")
                return "SL"
        # Trailing Stop
        if entry_atr_distance_pct <= 0:
            print(f"⚠️   {symbol}: entry_atr_distance_pct es 0, no se puede calcular el Trailing Stop.")
            return None
        # Trailing Stop MOMENTUM
        if trade_regime == "Momentum Breakout":
            # Se despeja el ATR
            atr_pct = entry_atr_distance_pct / self.sl_atr_multiplier_momentum
            ts_activation = self.ts_multiplier_activation_momentum * atr_pct
            ts_distance = self.ts_multiplier_distance_momentum * atr_pct
            # Verifica si ya se superó el umbral de activación
            if max_pnl_pct >= ts_activation:
                if debug:
                    print(f"💸  {symbol} Trailing Stop Activado (ATR-based). Threshold: {ts_activation*100:.4f}%, Max PnL: {max_pnl_pct*100:.4f}%")
                # Verifica si ya se superó el umbral de Take Profit
                if (max_pnl_pct - current_pnl_pct) >= ts_distance:
                    if debug:
                        print(f"💸  {symbol} Trailing Stop Ejecutado (ATR-based). Distance: {ts_distance*100:.4f}%, Drop: {(max_pnl_pct - current_pnl_pct)*100:.4f}%")
                    return "TS"
            else:
                if debug:
                    print(f"🤚  PnL ({current_pnl_pct*100:.2f}%) aún no es suficiente para activar el Trailing Stop (Req: {ts_activation*100:.2f}%)\n")
        # Trailing Stop BOLLINGER
        elif trade_regime == "Bollinger Reversion":
            # Se despeja el ATR
            atr_pct = entry_atr_distance_pct / self.sl_atr_multiplier_bollinger
            ts_activation = self.ts_multiplier_activation_bollinger * atr_pct
            ts_distance = self.ts_multiplier_distance_bollinger * atr_pct
            # Verifica si ya se superó el umbral de activación
            if max_pnl_pct >= ts_activation:
                if debug:
                    print(f"💸  {symbol} Trailing Stop Activado (ATR-based). Threshold: {ts_activation*100:.4f}%, Max PnL: {max_pnl_pct*100:.4f}%")
                # Verifica si ya se superó el umbral de Take Profit
                if (max_pnl_pct - current_pnl_pct) >= ts_distance:
                    if debug:
                        print(f"💸  {symbol} Trailing Stop Ejecutado (ATR-based). Distance: {ts_distance*100:.4f}%, Drop: {(max_pnl_pct - current_pnl_pct)*100:.4f}%")
                    return "TS"
            else:
                if debug:
                    print(f"🤚  PnL ({current_pnl_pct*100:.2f}%) aún no es suficiente para activar el Trailing Stop (Req: {ts_activation*100:.2f}%)\n")
        return None
