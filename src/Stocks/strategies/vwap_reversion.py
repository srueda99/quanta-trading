import pandas as pd
from .base_strategy import BaseStrategy

class VWAPReversion(BaseStrategy):
    # FUNCTION - De inicio para establecer el umbral de desviación
    def __init__(self, symbol, threshold=0.02):
        super().__init__(symbol)
        # El threshold se establece por defecto en 2% de desviación
        self.threshold = threshold 

    # FUNCTION - Calcula la línea del VWAP usando Pandas
    def calculate_vwap(self, df):
        today_utc = pd.Timestamp.now(tz='UTC').normalize()
        session_open = today_utc + pd.Timedelta(hours=14, minutes=30)    
        # Si el índice tiene timezone, filtra directamente
        if df.index.tz is not None:
            df = df[df.index >= session_open].copy()
        else:
            # Si viene sin timezone, convierte primero
            df = df[pd.to_datetime(df.index).tz_localize('UTC') >= session_open].copy()
        # Si no hay datos de hoy, retorna vacío
        if df.empty:
            return df
        # Se calcula el Precio Típico
        df.loc[:, 'Typical_Price'] = (df['high'] + df['low'] + df['close']) / 3
        # Se calcula el Numerador: Precio Típico * Volumen
        df.loc[:, 'PV'] = df['Typical_Price'] * df['volume']
        # Sumas acumulativas intradía
        df.loc[:, 'Cum_PV'] = df['PV'].cumsum()
        df.loc[:, 'Cum_Volume'] = df['volume'].cumsum()
        # El resultado final del VWAP
        df.loc[:, 'VWAP'] = df['Cum_PV'] / df['Cum_Volume']
        return df

    # FUNCTION - Genera la señal de compra o venta con nivel de convicción
    def generate_signal(self, df):
        # Se obtienen los cálculos del VWAP
        df = self.calculate_vwap(df)
        if df.empty:
            return {"signal": 0, "conviction": 0}
        # Se toma el último precio y el último VWAP calculado
        current_price = df['close'].iloc[-1]
        current_vwap = df['VWAP'].iloc[-1]
        # Medida de seguridad: Evita errores de división por cero o datos faltantes al inicio de la sesión
        if pd.isna(current_vwap) or current_vwap == 0:
            return {"signal": 0, "conviction": 0}
        # Lógica matemática de decisión
        lower_band = current_vwap * (1 - self.threshold)
        upper_band = current_vwap * (1 + self.threshold)
        # Calcula la desviación porcentual real del precio frente al VWAP
        deviation = abs(current_price - current_vwap) / current_vwap
        # Genera la señal y evalúa qué tan estirada está la "banda elástica" para asignar la convicción
        if current_price < lower_band:
            # Lógica para la señal de compra
            if deviation >= (self.threshold * 2):
                # Desviación extrema (el doble del umbral), alta probabilidad de rebote
                conviction = 9
            elif deviation >= (self.threshold * 1.5):
                # Desviación fuerte
                conviction = 7
            else:
                # Desviación normal
                conviction = 5
            return {"signal": 1, "conviction": conviction}
        # Lógica para la señal de venta
        elif current_price > upper_band:
            if deviation >= (self.threshold * 2):
                # Desviación extrema (el doble del umbral), alta probabilidad de rebote
                conviction = 9
            elif deviation >= (self.threshold * 1.5):
                # Desviación fuerte
                conviction = 7
            else:
                # Desviación normal
                conviction = 5
            return {"signal": -1, "conviction": conviction}
        else:
            # Precio cerca del VWAP -> ESPERAR
            return {"signal": 0, "conviction": 0}
