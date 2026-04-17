import pandas as pd
import numpy as np
from .base_strategy import BaseStrategy

class StatArbitrage(BaseStrategy):
    # FUNCTION - De inicio para configurar los pares y los umbrales estadísticos
    def __init__(self, symbol1, symbol2, window=20, z_threshold=2.0):
        # Se nombra la estrategia con los pares de símbolos (ej. "PEP_KO")
        super().__init__(f"{symbol1}_{symbol2}")
        self.symbol1 = symbol1
        self.symbol2 = symbol2
        # Ventana de tiempo, por defecto 20 velas
        self.window = window
        # Umbral de desviación estándar, por defecto 2 desviaciones estándar
        self.z_threshold = z_threshold

    # FUNCTION - Calcula el Ratio y el Z-Score del par de activos
    def calculate_zscore(self, df1, df2):
        # Se crea un nuevo DataFrame fusionando los precios de cierre de ambos activos
        df_merged = pd.DataFrame()
        df_merged.loc[:, 'close1'] = df1['close']
        df_merged.loc[:, 'close2'] = df2['close']
        # Limpia datos faltantes por si un activo no operó en un minuto específico
        df_merged = df_merged.dropna()
        # Calcula el Ratio entre ambos activos
        df_merged.loc[:, 'Ratio'] = df_merged['close1'] / df_merged['close2']
        # El shift(1) se usa para evitar sesgo de lookahead (elimina el valor de la vela actual)
        # Calcula la Media Móvil y la Desviación Estándar del Ratio de forma rodante
        df_merged.loc[:, 'Mean'] = df_merged['Ratio'].rolling(window=self.window).mean().shift(1)
        df_merged.loc[:, 'Std'] = df_merged['Ratio'].rolling(window=self.window).std().shift(1)
        # Calcula el Z-Score matemático
        df_merged.loc[:, 'Z_Score'] = (df_merged['Ratio'] - df_merged['Mean']) / df_merged['Std']
        # Retorna el DataFrame con los indicadores calculados
        return df_merged

    # FUNCTION - Genera la señal de compra cruzada o venta cruzada con nivel de convicción
    def generate_signal(self, df1, df2):
        # Se obtienen los cálculos estadísticos
        df_merged = self.calculate_zscore(df1, df2)
        # Medida de seguridad: Si no hay datos suficientes para la ventana estadística, espera
        if df_merged.empty or pd.isna(df_merged['Z_Score'].iloc[-1]):
            return {"signal": 0, "conviction": 0}
        # Extrae el Z-Score de la vela actual
        current_z = df_merged['Z_Score'].iloc[-1]
        # Valor absoluto para evaluar la fuerza sin importar si es positivo o negativo
        abs_z = abs(current_z)
        # Lógica matemática de decisión y asignación de convicción
        if current_z < -self.z_threshold:
            # Lógica para la señal de compra
            if abs_z >= 3.0:
                # Anormalidad estadística extrema (99.7%)
                conviction = 9
            elif abs_z >= 2.5:
                # Fuerte desviación (98.7%)
                conviction = 7
            else:
                # Desviación estándar cruzando el umbral
                conviction = 5
            return {"signal": 1, "conviction": conviction}
        # Lógica para la señal de venta
        elif current_z > self.z_threshold:
            if abs_z >= 3.0:
                # Anormalidad estadística extrema (99.7%)
                conviction = 9
            elif abs_z >= 2.5:
                # Fuerte desviación (98.7%)
                conviction = 7
            else:
                # Desviación estándar cruzando el umbral
                conviction = 5
            return {"signal": -1, "conviction": conviction}
        else:
            # Los activos se mueven dentro de su correlación normal -> ESPERAR
            return {"signal": 0, "conviction": 0}