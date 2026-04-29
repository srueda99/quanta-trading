import pandas as pd
import numpy as np
from .base_strategy import BaseStrategy

class MomentumBreakout(BaseStrategy):
    """
    Estrategia de ruptura de momentum con pullback.
    Cuando el precio rompe una resistencia o soporte con fuerza,
    se espera que continúe esa tendencia.
    """
    # FUNCTION - Inicializa la estrategia
    def __init__(self, symbol, lookback=20, rsi_window=14, rsi_max=80, rsi_min=30, pullback_multiplier=0.5, atr_window=14):
        super().__init__(symbol)
        self.lookback = lookback
        self.rsi_window = rsi_window
        self.rsi_max = rsi_max
        self.rsi_min = rsi_min
        self.pullback_multiplier = pullback_multiplier
        self.atr_window = atr_window

    # FUNCTION - Calcula los indicadores necesarios para la estrategia
    def calculate_indicators(self, df):
        df = df.copy(deep=True)
        # Calcula la resistencia y el soporte
        resistance = df['high'].rolling(window=self.lookback).max().shift(1)
        support = df['low'].rolling(window=self.lookback).min().shift(1)
        # Obtiene el RSI
        delta = df['close'].diff()
        gain = delta.where(delta > 0, 0.0)
        loss = -delta.where(delta < 0, 0.0)
        avg_gain = gain.ewm(alpha=1/self.rsi_window, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1/self.rsi_window, adjust=False).mean()
        rs = avg_gain / np.where(avg_loss == 0, 1e-10, avg_loss)
        rsi = 100 - (100 / (1 + rs))
        # Cálculo del ATR
        prev_close = df['close'].shift(1)
        tr1 = df['high'] - df['low']
        tr2 = (df['high'] - prev_close).abs()
        tr3 = (df['low'] - prev_close).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=self.atr_window).mean()
        # Se asignan los indicadores al DataFrame
        df = df.assign(Resistance=resistance, Support=support, RSI=rsi, ATR=atr)
        return df

    # FUNCTION - Genera la señal de compra o venta
    def generate_signal(self, df, allowed_direction, bypass):
        df = self.calculate_indicators(df)
        # Obtiene los valores actuales
        current_close      = df['close'].iloc[-2]
        current_resistance = df['Resistance'].iloc[-2]
        current_support    = df['Support'].iloc[-2]
        current_rsi        = df['RSI'].iloc[-2]
        current_atr        = df['ATR'].iloc[-2]
        # Verifica si hay datos suficientes
        if pd.isna(current_resistance) or pd.isna(current_rsi) or pd.isna(current_atr):
            return {"signal": 0, "conviction": 0, "rsi": "N/A", "note": "Datos insuficientes"}
        # Lógica de compra LONG
        if allowed_direction == "LONG":
            recent_closes      = df['close'].iloc[-5:-2]
            breakout_confirmed = (recent_closes > current_resistance).any()
            pullback_distance  = self.pullback_multiplier * current_atr
            lower_bound = current_resistance - pullback_distance
            upper_bound = current_resistance + pullback_distance
            in_pullback_zone = False
            # Si la puntuación de MarketAnalyzer fue casi perfecta, hace ByPass del Pullback
            if bypass:
                in_pullback_zone = True
            else:
                in_pullback_zone = lower_bound <= current_close <= upper_bound
            # Asignacion de conviccion según RSI
            if breakout_confirmed and in_pullback_zone:
                if current_rsi <= (self.rsi_max - 10):
                    conviction = 9
                elif current_rsi <= (self.rsi_max - 5):
                    conviction = 8
                elif current_rsi < self.rsi_max:
                    conviction = 7
                elif current_rsi <= (self.rsi_max + 5):
                    conviction = 6
                elif current_rsi <= (self.rsi_max + 10):
                    conviction = 5
                else:
                    return {"signal": 0, "conviction": 0, "rsi": current_rsi, "note": f"RSI muy alto para pullback ({current_rsi:.1f})"}
                return {"signal": 1, "conviction": conviction, "rsi": current_rsi, "note": "LONG OK"}
        # Lógica de venta SHORT
        elif allowed_direction == "SHORT":
            recent_closes       = df['close'].iloc[-5:-2]
            breakdown_confirmed = (recent_closes < current_support).any()
            pullback_distance   = self.pullback_multiplier * current_atr
            lower_bound = current_support - pullback_distance
            upper_bound = current_support + pullback_distance
            in_pullback_zone = False
            # Si la puntuación de MarketAnalyzer fue casi perfecta, hace ByPass del Pullback
            if bypass:
                in_pullback_zone = True
            else:
                in_pullback_zone = lower_bound <= current_close <= upper_bound
            # Asignacion de conviccion según RSI
            if breakdown_confirmed and in_pullback_zone:
                if current_rsi >= (self.rsi_min + 10):
                    conviction = 9
                elif current_rsi >= (self.rsi_min + 5):
                    conviction = 8
                elif current_rsi >= self.rsi_min:
                    conviction = 7
                elif current_rsi >= (self.rsi_min - 5):
                    conviction = 6
                elif current_rsi >= (self.rsi_min - 10):
                    conviction = 5
                else:
                    return {"signal": 0, "conviction": 0, "rsi": current_rsi, "note": f"RSI muy bajo para pullback ({current_rsi:.1f})"}
                return {"signal": -1, "conviction": conviction, "rsi": current_rsi, "note": "SHORT OK"}
        return {"signal": 0, "conviction": 0, "rsi": current_rsi, "note": "No se cumplieron las condiciones"}
