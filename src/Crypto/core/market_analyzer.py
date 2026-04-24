import pandas as pd
import numpy as np

class MarketAnalyzer:
    """
    Analiza el estado actual del mercado y determina:
    - El régimen actual (MOMENTUM o BOLLINGER)
    - La dirección permitida (LONG o SHORT)
    - Si el mercado está en condiciones óptimas para operar
    """
    # FUNCTION - De inicio para obtener los parámetros del JSON
    def __init__(self, config):
        self.atr_window = config['strategy_parameters']['atr_filter']['window']
        self.min_atr_pct = config['strategy_parameters']['atr_filter']['min_atr_pct']
        self.max_atr_pct = config['strategy_parameters']['atr_filter']['max_atr_pct']
        self.ema_window = config['strategy_parameters']['ema_trend']['window']
        self.min_slope_pct = config['strategy_parameters']['ema_trend']['min_slope_pct']
        self.slope_lookback = config['strategy_parameters']['ema_trend']['slope_lookback']
        self.vol_window = config['strategy_parameters']['regime']['vol_window']
        self.rvol_expansion = config['strategy_parameters']['regime']['rvol_expansion']
        self.rvol_compression = config['strategy_parameters']['regime']['rvol_compression']
        self.current_index = config['strategy_parameters']['regime']['index']

    # FUNCTION - Calcula los indicadores necesarios para el análisis
    def _calculate_indicators(self, df):
        df = df.copy(deep=True)
        # Calcula el indicador ATR
        prev_close = df['close'].shift(1)
        tr1 = df['high'] - df['low']
        tr2 = (df['high'] - prev_close).abs()
        tr3 = (df['low'] - prev_close).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=self.atr_window).mean()
        # Agrega los indicadores al DataFrame
        df = df.assign(
            tr=tr,
            atr=atr,
            atr_pct=atr / df['close'],
            atr_avg=atr.rolling(window=self.vol_window).mean(),
            ema_macro=df['close'].ewm(span=self.ema_window, adjust=False).mean(),
            sma_mid=df['close'].rolling(window=20).mean(),
            vol_avg=df['volume'].rolling(window=self.vol_window).mean(),
        )
        # Calcula el indicador RVOL
        df = df.assign(
            rvol=np.where(df['vol_avg'] == 0, 0, df['volume'] / df['vol_avg'])
        )
        return df

    # FUNCTION - Evalúa el mercado y determina el régimen
    def evaluate_market(self, df):
        # Verifica que el DataFrame tenga suficientes datos
        if df.empty or len(df) < (self.ema_window + self.slope_lookback + 5):
            return {"regime": "SKIP", "reason": "Data insuficiente"}
        # Calcula indicadores
        df = self._calculate_indicators(df)
        critical_cols = ['atr', 'atr_pct', 'atr_avg', 'ema_macro', 'rvol', 'sma_mid']
        if df[critical_cols].iloc[-2].isna().any():
            return {"regime": "SKIP", "reason": "No se pudo calcular los indicadores"}
        # Obtiene los valores actuales
        current_idx = self.current_index
        prev_idx = current_idx - self.slope_lookback
        current_close   = df['close'].iloc[current_idx]
        current_atr     = df['atr'].iloc[current_idx]
        current_atr_pct = df['atr_pct'].iloc[current_idx]
        current_atr_avg = df['atr_avg'].iloc[current_idx]
        current_rvol    = df['rvol'].iloc[current_idx]
        current_ema     = df['ema_macro'].iloc[current_idx]
        prev_ema        = df['ema_macro'].iloc[prev_idx]
        current_sma     = df['sma_mid'].iloc[current_idx]
        # Filtro de ATR - Activo muy volátil o muy plano
        if current_atr_pct > self.max_atr_pct:
            return {"regime": "SKIP", "reason": f"Activo demasiado volátil. ATR: {current_atr_pct:.4f}"}
        if current_atr_pct < self.min_atr_pct:
            return {"regime": "SKIP", "reason": f"Activo demasiado plano. ATR: {current_atr_pct:.4f}"}
        # Determinación de régimen
        regime = None
        if current_rvol >= self.rvol_expansion and current_atr > current_atr_avg:
            regime = "MOMENTUM"
        elif current_rvol <= self.rvol_compression and current_atr < current_atr_avg:
            regime = "BOLLINGER"
        else:
            return {"regime": "SKIP", "reason": f"Zona Gris. RVOL: {current_rvol:.2f}"}
        # Determinación de dirección
        allowed_direction = None
        # Si es MOMENTUM se evalúa la pendiente de la EMA
        if regime == "MOMENTUM":
            ema_slope = (current_ema - prev_ema) / prev_ema
            if abs(ema_slope) < self.min_slope_pct:
                return {"regime": "SKIP", "reason": f"Slope plano para MOMENTUM ({ema_slope:.5f})"}
            # Si la vela cierra por encima de la línea de la EMA, se permite LONG
            if current_close > current_ema and ema_slope > 0:
                allowed_direction = "LONG"
            # Si la vela cierra por debajo de la línea de la EMA, se permite SHORT
            elif current_close < current_ema and ema_slope < 0:
                allowed_direction = "SHORT"
            # El cierre de la vela no coincide con la pendiente de la EMA (Bull Trap / Bear Trap)
            else:
                return {"regime": "SKIP", "reason": "Contradicción Precio/Slope en MOMENTUM"}
        # Si es BOLLINGER se evalúa el precio vs la banda media de la SMA
        elif regime == "BOLLINGER":
            # Precio por debajo de la banda, se espera un rebote al alza
            if current_close < current_sma:
                allowed_direction = "LONG"
            # Precio por encima de la banda, se espera un rebote a la baja
            elif current_close > current_sma:
                allowed_direction = "SHORT"
            # Precio oscilando dentro de la banda
            else:
                return {"regime": "SKIP", "reason": "Precio oscilando dentro de la banda de SMA"}
        # Devuelve el diagnóstico del mercado
        return {
            "regime": regime,
            "allowed_direction": allowed_direction,
            "atr": current_atr,
            "close": current_close
        }
