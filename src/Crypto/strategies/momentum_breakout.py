import pandas as pd
from .base_strategy import BaseStrategy

class MomentumBreakout(BaseStrategy):
    # FUNCTION - De inicio para establecer los indicadores
    def __init__(self, symbol, lookback=20, vol_multiplier=2.5):
        super().__init__(symbol)
        # lookback es el número de velas previas para calcular el máximo/mínimo, por defecto en 20 velas
        self.lookback = lookback
        # vol_multiplier es el aumento base de volumen requerido para confirmar la ruptura (150% más)
        self.vol_multiplier = vol_multiplier

    # FUNCTION - Calcula los niveles de resistencia, soporte y volumen promedio
    def calculate_indicators(self, df):
        df = df.copy(deep=True)
        # Parsea los datos a float de forma vectorizada
        cols_to_float = ['high', 'low', 'close', 'volume']
        df.loc[:, cols_to_float] = df[cols_to_float].astype(float)
        # El shift(1) se usa para evitar sesgo de lookahead (elimina el valor de la vela actual)
        # Se obtiene el máximo de las velas anteriores (Resistencia)
        df.loc[:, 'Resistance'] = df['high'].rolling(window=self.lookback).max().shift(1)
        # Se obtiene el mínimo de las velas anteriores (Soporte)
        df.loc[:, 'Support'] = df['low'].rolling(window=self.lookback).min().shift(1)
        # Se obtiene el volumen promedio de las velas anteriores
        df.loc[:, 'Avg_Volume'] = df['volume'].rolling(window=self.lookback).mean().shift(1)
        # Se retorna el DataFrame con los indicadores calculados
        return df

    # FUNCTION - Genera la señal matemática de ruptura con nivel de convicción
    def generate_signal(self, df):
        # Se obtienen los cálculos de indicadores
        df = self.calculate_indicators(df)
        # Extrae los datos de la vela actual (la última fila del DataFrame)
        current_close = df['close'].iloc[-2]
        current_volume = df['volume'].iloc[-2]
        # Extrae los niveles del mercado en este preciso momento
        current_resistance = df['Resistance'].iloc[-2]
        current_support = df['Support'].iloc[-2]
        avg_volume = df['Avg_Volume'].iloc[-2]
        # Emite señal de espera si no hay datos suficientes o el volumen promedio es 0 (evita division por cero)
        if pd.isna(current_resistance) or pd.isna(avg_volume) or avg_volume == 0:
            return {"signal": 0, "conviction": 0}
        # Calculamos la proporción del volumen actual contra el promedio
        vol_ratio = current_volume / avg_volume
        # Lógica para la señal de compra (Long)
        if current_close > current_resistance and vol_ratio >= self.vol_multiplier:
            # Volumen masivo (Ballena)
            if vol_ratio >= 4.0:
                conviction = 9
            # Volumen muy alto
            elif vol_ratio >= 3.0:
                conviction = 7
            # Volumen normal de ruptura
            else:
                conviction = 5
            return {"signal": 1, "conviction": conviction}
        # Lógica para la señal de venta (Short)
        elif current_close < current_support and vol_ratio >= self.vol_multiplier:
            # Volumen masivo (Ballena)
            if vol_ratio >= 4.0:
                conviction = 9
            # Volumen muy alto
            elif vol_ratio >= 3.0:
                conviction = 7
            # Volumen normal de ruptura
            else:
                conviction = 5
            return {"signal": -1, "conviction": conviction}
        else:
            # No hay ruptura o falta volumen para confirmarla -> ESPERAR
            return {"signal": 0, "conviction": 0}
