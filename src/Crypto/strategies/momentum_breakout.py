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
    def __init__(self, symbol, lookback=20, rsi_window=14, rsi_max=75, rsi_min=50, atr_window=14, market_weight=0.5, pullback_weight=0.25, rsi_weight=0.25):
        super().__init__(symbol)
        self.lookback = lookback
        self.rsi_window = rsi_window
        self.rsi_max = rsi_max
        self.rsi_min = rsi_min
        self.atr_window = atr_window
        self.market_weight = market_weight
        self.pullback_weight = pullback_weight
        self.rsi_weight = rsi_weight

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
    def generate_signal(self, df, allowed_direction, market_score):
        df = self.calculate_indicators(df)
        # Inicialización de variables
        pullback_score = 0
        rsi_score      = 0
        conviction     = 0
        pullback_note  = ""
        rsi_note       = ""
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
            # recent_highs       = df['high'].iloc[-8:-1]
            # breakout_confirmed = (recent_highs > current_resistance).any()
            breakout_confirmed = (current_close > current_resistance) or (df['high'].iloc[-2] > current_resistance)
            if breakout_confirmed:
                # Asignación de convicción según Pullback
                baseline = current_resistance
                if baseline <= current_close <= (baseline + 0.5 * current_atr):
                    pullback_score = 9
                    pullback_note = "Golden Zone"
                elif (baseline + 0.5 * current_atr) < current_close <= (baseline + 1.5 * current_atr):
                    pullback_score = 8
                    pullback_note = "Pullback Superficial"
                elif (baseline - 0.5 * current_atr) <= current_close < baseline:
                    pullback_score = 7
                    pullback_note = "Pullback Profundo"
                elif (baseline + 1.5 * current_atr) < current_close <= (baseline + 2.0 * current_atr):
                    pullback_score = 4
                    pullback_note = "Sin Pullback"
                elif current_close > (baseline + 2.0 * current_atr):
                    pullback_score = 2
                    pullback_note = "Sobreextendido (FOMO)"
                else:
                    pullback_score = 0
                    pullback_note = "Estructura Rota"
                # Asignacion de convicción según RSI
                if current_rsi <= (self.rsi_max - 10):
                    rsi_score = 9
                    rsi_note = "RSI Pleno"
                elif current_rsi <= (self.rsi_max - 5):
                    rsi_score = 8
                    rsi_note = "RSI Bueno"
                elif current_rsi <= self.rsi_max:
                    rsi_score = 7
                    rsi_note = "RSI Neutro"
                elif current_rsi <= (self.rsi_max + 5):
                    rsi_score = 6
                    rsi_note = "RSI Alto"
                elif current_rsi <= (self.rsi_max + 10):
                    rsi_score = 5
                    rsi_note = "RSI Sobrecalentado"
                else:
                    rsi_score = 0
                    rsi_note = f"RSI en Zona de Peligro ({current_rsi:.1f})"
            else:
                return {"signal": 0, "conviction": 0, "rsi": current_rsi, "note": "Aún no se ha dado la ruptura de la resistencia"}
            # Escalar el Market Score
            normalized_market_score = (market_score / 16) * 9
            # Calcula la convicción según los pesos asignados
            conviction = (self.market_weight * normalized_market_score) + \
                         (self.pullback_weight * pullback_score) + \
                         (self.rsi_weight * rsi_score)
            conviction = int(round(conviction))
            # Castigo de RSI y Pullback en 0
            if rsi_score == 0 or pullback_score == 0:
                conviction = 0
            # Generación de señal
            return {"signal": 1, "conviction": conviction, "rsi": current_rsi, "note": f"{pullback_note} & {rsi_note}"}
        # Lógica de venta SHORT
        elif allowed_direction == "SHORT":
            # recent_lows        = df['low'].iloc[-8:-1]
            # breakout_confirmed = (recent_lows < current_support).any()
            breakout_confirmed = (current_close < current_support) or (df['low'].iloc[-2] < current_support)
            if breakout_confirmed:
                # Asignación de convicción según Pullback
                baseline = current_support
                if (baseline - 0.5 * current_atr) <= current_close <= baseline:
                    pullback_score = 9
                    pullback_note = "Golden Zone"
                elif (baseline - 1.5 * current_atr) <= current_close < (baseline - 0.5 * current_atr):
                    pullback_score = 8
                    pullback_note = "Pullback Superficial"
                elif baseline < current_close <= (baseline + 0.5 * current_atr):
                    pullback_score = 7
                    pullback_note = "Pullback Profundo"
                elif (baseline - 2.0 * current_atr) <= current_close < (baseline - 1.5 * current_atr):
                    pullback_score = 4
                    pullback_note = "Sin Pullback"
                elif current_close < (baseline - 2.0 * current_atr):
                    pullback_score = 2
                    pullback_note = "Sobreextendido (Panic)"
                else:
                    pullback_score = 0
                    pullback_note = "Estructura Rota"
                # Asignacion de convicción según RSI
                if current_rsi >= (self.rsi_min + 10):
                    rsi_score = 9
                    rsi_note = "RSI Pleno"
                elif current_rsi >= (self.rsi_min + 5):
                    rsi_score = 8
                    rsi_note = "RSI Bueno"
                elif current_rsi >= self.rsi_min:
                    rsi_score = 7
                    rsi_note = "RSI Neutro"
                elif current_rsi >= (self.rsi_min - 5):
                    rsi_score = 6
                    rsi_note = "RSI Bajo"
                elif current_rsi >= (self.rsi_min - 10):
                    rsi_score = 5
                    rsi_note = "RSI Sobrevendido"
                else:
                    rsi_score = 0
                    rsi_note = f"RSI en Zona de Peligro ({current_rsi:.1f})"
            else:
                return {"signal": 0, "conviction": 0, "rsi": current_rsi, "note": "Aún no se ha dado la ruptura del soporte"}
            # Escalar el Market Score
            normalized_market_score = (market_score / 16) * 9
            # Calcula la convicción según los pesos asignados
            conviction = (self.market_weight * normalized_market_score) + \
                         (self.pullback_weight * pullback_score) + \
                         (self.rsi_weight * rsi_score)
            conviction = int(round(conviction))
            # Castigo de RSI y Pullback en 0
            if rsi_score == 0 or pullback_score == 0:
                conviction = 0
            # Generación de señal
            return {"signal": -1, "conviction": conviction, "rsi": current_rsi, "note": f"{pullback_note} & {rsi_note}"}
        else:
            return {"signal": 0, "conviction": 0, "rsi": current_rsi, "note": "No se cumplieron las condiciones"}
