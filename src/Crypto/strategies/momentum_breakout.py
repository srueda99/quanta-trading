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
    def __init__(self, symbol, lookback=20, rsi_window=14, rsi_max=85, rsi_min=30, pullback_tolerance=0.005):
        super().__init__(symbol)
        self.lookback = lookback
        self.rsi_window = rsi_window
        self.rsi_max = rsi_max
        self.rsi_min = rsi_min
        self.pullback_tolerance = pullback_tolerance

    # FUNCTION - Calcula los indicadores necesarios para la estrategia
    def calculate_indicators(self, df):
        # Se copia el DataFrame para no modificar el original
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
        # Se asignan los indicadores al DataFrame
        df = df.assign(Resistance=resistance, Support=support, RSI=rsi)
        return df

    # FUNCTION - Genera la señal de compra o venta
    def generate_signal(self, df, allowed_direction):
        df = self.calculate_indicators(df)
        # Obtiene los valores actuales
        current_close    = df['close'].iloc[-2]
        prev_close       = df['close'].iloc[-3]
        current_resistance = df['Resistance'].iloc[-2]
        current_support    = df['Support'].iloc[-2]
        current_rsi      = df['RSI'].iloc[-2]
        # Verifica si hay datos suficientes
        if pd.isna(current_resistance) or pd.isna(current_rsi):
            return {"signal": 0, "conviction": 0}
        # Calcula el RSI mínimo para short
        rsi_min_for_short = max(100 - self.rsi_max, self.rsi_min)
        # Lógica de compra LONG
        if allowed_direction == "LONG":
            recent_closes      = df['close'].iloc[-5:-2]
            breakout_confirmed = (recent_closes > current_resistance).any()
            in_pullback_zone   = current_close <= current_resistance * (1 + self.pullback_tolerance)
            is_cool            = current_rsi < self.rsi_max
            # Se genera la señal con su convicción
            if breakout_confirmed and in_pullback_zone and is_cool:
                if current_rsi <= 65:
                    conviction = 9
                elif current_rsi < 70:
                    conviction = 7
                else:
                    conviction = 5
                return {"signal": 1, "conviction": conviction}
        # Lógica de venta SHORT
        elif allowed_direction == "SHORT":
            recent_closes      = df['close'].iloc[-5:-2]
            breakdown_confirmed = (recent_closes < current_support).any()
            in_pullback_zone    = current_close >= current_support * (1 - self.pullback_tolerance)
            is_cool             = current_rsi > rsi_min_for_short
            # Se genera la señal con su convicción
            if breakdown_confirmed and in_pullback_zone and is_cool:
                if current_rsi >= 40:
                    conviction = 9
                elif current_rsi > 35:
                    conviction = 7
                else:
                    conviction = 5
                return {"signal": -1, "conviction": conviction}
        # Ninguna condición se cumplió
        return {"signal": 0, "conviction": 0}
