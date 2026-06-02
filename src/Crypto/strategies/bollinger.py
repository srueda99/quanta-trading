import pandas as pd
import numpy as np
from .base_strategy import BaseStrategy

class BollingerReversion(BaseStrategy):
    """
    Estrategia de reversión a la media usando Bandas de Bollinger y RSI.
    Cuando el precio de un activo toca las bandas, se espera que rebote.
    Solo aplica cuando el volumen es bajo.
    """
    # FUNCTION - Inicializa la estrategia
    def __init__(self, symbol, window=20, std_dev=2.0, rsi_oversold=30, rsi_overbought=70):
        super().__init__(symbol)
        self.window = window
        self.std_dev = std_dev
        self.rsi_oversold = rsi_oversold
        self.rsi_overbought = rsi_overbought

    # FUNCTION - Calcula los indicadores necesarios
    def calculate_indicators(self, df):
        # Se copia el DataFrame para no modificar el original
        df = df.copy(deep=True)
        # Calcula la media móvil simple
        sma = df['close'].rolling(window=self.window).mean()
        # Calcula la desviación estándar
        std = df['close'].rolling(window=self.window).std()
        # Calcula las bandas de Bollinger
        upper_band = sma + (std * self.std_dev)
        lower_band = sma - (std * self.std_dev)
        # Se asignan los indicadores al DataFrame
        df = df.assign(SMA=sma, Upper_Band=upper_band, Lower_Band=lower_band)
        return df

    # FUNCTION - Genera la señal de compra o venta
    def generate_signal(self, df, allowed_direction, score, rsi_value):
        df = self.calculate_indicators(df)
        # Se inicializan variables
        rsi_note = ""
        conviction = 0
        # Se obtienen los valores actuales
        current_close = df['close'].iloc[-2]
        current_lower = df['Lower_Band'].iloc[-2]
        current_upper = df['Upper_Band'].iloc[-2]
        # Extrae high y low de la vela anterior para el análisis de mechas
        prev_close    = df['close'].iloc[-3]
        prev_low      = df['low'].iloc[-3]
        prev_high     = df['high'].iloc[-3]
        prev_lower    = df['Lower_Band'].iloc[-3]
        prev_upper    = df['Upper_Band'].iloc[-3]
        # Verifica si hay datos suficientes
        if pd.isna(current_lower) or pd.isna(rsi_value):
            return {"signal": 0, "conviction": 0, "rsi": "N/A", "note": "Datos insuficientes"}
        # Lógica de compra LONG
        if allowed_direction == "LONG":
            # Se valida si el mínimo tocó la banda
            recent_lows  = df['low'].iloc[-5:-2]
            recent_lower = df['Lower_Band'].iloc[-5:-2]
            band_was_touched = (recent_lows <= recent_lower).any()
            price_reversed   = current_close > current_lower # * 1.0025 # Descomentar si el WinRate de LONG es muy bajo.
            # Se genera la señal con su convicción
            if band_was_touched and price_reversed:
                if rsi_value <= (self.rsi_oversold - 10):
                    conviction = 9
                    rsi_note = "RSI Pleno"
                elif rsi_value <= (self.rsi_oversold - 5):
                    conviction = 8
                    rsi_note = "RSI Bueno"
                elif rsi_value <= self.rsi_oversold:
                    conviction = 7
                    rsi_note = "RSI Neutro"
                elif rsi_value <= (self.rsi_oversold + 5):
                    rsi_note = "RSI Alto"
                    conviction = 6
                elif rsi_value <= (self.rsi_oversold + 10):
                    rsi_note = "RSI Sobrecalentado"
                    conviction = 5
                else:
                    return {"signal": 0, "conviction": 0, "rsi": rsi_value, "note": f"RSI muy alto ({rsi_value:.1f})"}
                # Bonificación por rechazo de banda (Hammer)
                body_size = abs(current_close - df['open'].iloc[-2])
                lower_wick = min(current_close, df['open'].iloc[-2]) - df['low'].iloc[-2]
                # Si la mecha es más grande que el cuerpo, es un fuerte rechazo
                if lower_wick > body_size * 1.5:
                    conviction = min(9, conviction + 1)
                    rsi_note += " + Fuerte Rechazo"
                return {"signal": 1, "conviction": conviction, "rsi": rsi_value, "note": rsi_note}
        # Lógica de venta SHORT
        elif allowed_direction == "SHORT":
            # Se valida si el máximo tocó la banda
            recent_highs = df['high'].iloc[-5:-2]
            recent_upper = df['Upper_Band'].iloc[-5:-2]
            band_was_touched = (recent_highs >= recent_upper).any()
            price_reversed   = current_close < current_upper # * 0.9975 # Descomentar si el WinRate de SHORT es muy bajo.
            # Se genera la señal con su convicción
            if band_was_touched and price_reversed:
                if rsi_value >= (self.rsi_overbought + 10):
                    conviction = 9
                    rsi_note = "RSI Pleno"
                elif rsi_value >= (self.rsi_overbought + 5):
                    conviction = 8
                    rsi_note = "RSI Bueno"
                elif rsi_value >= self.rsi_overbought:
                    conviction = 7
                    rsi_note = "RSI Neutro"
                elif rsi_value >= (self.rsi_overbought - 5):
                    conviction = 6
                    rsi_note = "RSI Bajo"
                elif rsi_value >= (self.rsi_overbought - 10):
                    rsi_note = "RSI Sobrevendido"
                    conviction = 5
                else:
                    return {"signal": 0, "conviction": 0, "rsi": rsi_value, "note": f"RSI muy bajo ({rsi_value:.1f})"}
                # Bonificación por rechazo de banda (Shooting Star)
                body_size = abs(current_close - df['open'].iloc[-2])
                upper_wick = df['high'].iloc[-2] - max(current_close, df['open'].iloc[-2])
                # Si la mecha es más grande que el cuerpo, es un fuerte rechazo
                if upper_wick > body_size * 1.5:
                    conviction = min(9, conviction + 1)
                    rsi_note += " + Fuerte Rechazo"
                return {"signal": -1, "conviction": conviction, "rsi": rsi_value, "note": rsi_note}
        # Ninguna condición se cumplió
        return {"signal": 0, "conviction": 0, "rsi": rsi_value, "note": "El precio no se encuentra en una zona de reversión"}
