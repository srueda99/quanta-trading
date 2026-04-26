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
        # Parámetros de ATR
        self.atr_window = config['strategy_parameters']['atr_filter']['window']
        self.min_atr_pct = config['strategy_parameters']['atr_filter']['min_atr_pct']
        self.max_atr_pct = config['strategy_parameters']['atr_filter']['max_atr_pct']
        # Parámetros de EMA
        self.ema_window = config['strategy_parameters']['ema_trend']['window']
        self.min_slope_momentum = config['strategy_parameters']['ema_trend']['min_slope_momentum']
        self.max_slope_bollinger = config['strategy_parameters']['ema_trend']['max_slope_bollinger']
        self.slope_lookback = config['strategy_parameters']['ema_trend']['slope_lookback']
        # Parámetros de ADX
        self.adx_window = config['strategy_parameters']['adx']['window']
        self.min_adx_momentum = config['strategy_parameters']['adx']['min_adx_momentum']
        self.max_adx_bollinger = config['strategy_parameters']['adx']['max_adx_bollinger']
        # Parámetros de Volumen
        self.vol_window = config['strategy_parameters']['regime']['vol_window']
        self.rvol_expansion = config['strategy_parameters']['regime']['rvol_expansion']
        self.rvol_compression = config['strategy_parameters']['regime']['rvol_compression']
        # Índice actual
        self.current_index = config['strategy_parameters']['regime']['index']

    # FUNCTION - Calcula los indicadores necesarios para el análisis
    def _calculate_indicators(self, df):
        df = df.copy(deep=True)
        # Cálculo del ATR
        prev_close = df['close'].shift(1)
        tr1 = df['high'] - df['low']
        tr2 = (df['high'] - prev_close).abs()
        tr3 = (df['low'] - prev_close).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        atr = tr.rolling(window=self.atr_window).mean()
        # Cálculo de EMA
        ema_macro = df['close'].ewm(span=self.ema_window, adjust=False).mean()
        sma_mid = df['close'].rolling(window=20).mean()
        # Cálculo de Volumen
        vol_avg = df['volume'].rolling(window=self.vol_window).mean()
        rvol = np.where(vol_avg == 0, 0, df['volume'] / vol_avg)
        # Cálculo de ADX
        up_move = df['high'] - df['high'].shift(1)
        down_move = df['low'].shift(1) - df['low']
        plus_dm = pd.Series(
            np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), 
            index=df.index
        )
        minus_dm = pd.Series(
            np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), 
            index=df.index
        )
        tr_smooth = tr.rolling(self.adx_window).sum()
        plus_di = 100 * (plus_dm.rolling(self.adx_window).sum() / tr_smooth)
        minus_di = 100 * (minus_dm.rolling(self.adx_window).sum() / tr_smooth)
        dx = (abs(plus_di - minus_di) / (plus_di + minus_di + 1e-10)) * 100
        adx = dx.ewm(alpha=1/self.adx_window, adjust=False).mean()
        # Agrega los indicadores al DataFrame
        df = df.assign(
            tr=tr,
            atr=atr,
            atr_pct=atr / df['close'],
            atr_avg=atr.rolling(window=self.vol_window).mean(),
            ema_macro=ema_macro,
            sma_mid=sma_mid,
            vol_avg=vol_avg,
            rvol=rvol,
            adx=adx
        )
        return df

    # FUNCTION - Evalúa el mercado y determina el régimen
    def evaluate_market(self, df):
        if df.empty or len(df) < (self.ema_window + self.slope_lookback + 10):
            return {"regime": "SKIP", "reason": "Data insuficiente"}
        df = self._calculate_indicators(df)
        current_idx = self.current_index
        prev_idx = current_idx - self.slope_lookback
        # Inicializa los valores actuales
        current_close = df['close'].iloc[current_idx]
        current_atr = df['atr'].iloc[current_idx]
        current_atr_pct = df['atr_pct'].iloc[current_idx]
        current_atr_avg = df['atr_avg'].iloc[current_idx]
        current_rvol = df['rvol'].iloc[current_idx]
        current_ema = df['ema_macro'].iloc[current_idx]
        prev_ema = df['ema_macro'].iloc[prev_idx]
        current_sma = df['sma_mid'].iloc[current_idx]
        current_adx = df['adx'].iloc[current_idx]
        # Filtro base de volatilidad
        if current_atr_pct > self.max_atr_pct:
            return {"regime": "SKIP", "reason": f"Volatilidad extrema ({current_atr_pct:.4f})"}
        if current_atr_pct < self.min_atr_pct:
            return {"regime": "SKIP", "reason": f"Mercado muerto ({current_atr_pct:.4f})"}
        # Cálculo de la pendiente real de la Media Móvil
        ema_slope = (current_ema - prev_ema) / prev_ema
        # Detección de régimen
        # MOMENTUM
        if (
            # Debe haber suficiente volumen
            current_rvol >= self.rvol_expansion
            # Las velas deben ser más grandes del promedio
            and current_atr >= current_atr_avg
            # La pendiente debe ser pronunciada
            and abs(ema_slope) >= self.min_slope_momentum
            # Tendencia de mercado fuerte
            and current_adx >= self.min_adx_momentum
        ):
            regime = "MOMENTUM"
        # BOLLINGER
        elif (
            # Volumen bajo
            current_rvol <= self.rvol_compression
            # Las velas deben rondar el promedio
            and current_atr <= current_atr_avg * 1.1
            # Sin tendencia de mercado
            and current_adx <= self.max_adx_bollinger
        ):
            regime = "BOLLINGER"
        # Tierra de nadie
        else:
            return {
                "regime": "SKIP",
                "reason": f"Zona gris | RVOL: {current_rvol:.2f} | ATR: {current_atr:.4f} | ATR_AVG: {current_atr_avg:.4f} | EMA_SLOPE: {ema_slope:.4f} | ADX: {current_adx:.2f}"
            }
        # Dirección permitida
        # MOMENTUM
        if regime == "MOMENTUM":
            # Si el precio está por encima de la EMA y la pendiente es positiva, es LONG
            if current_close > current_ema and ema_slope > 0:
                direction = "LONG"
            # Si el precio está por debajo de la EMA y la pendiente es negativa, es SHORT
            elif current_close < current_ema and ema_slope < 0:
                direction = "SHORT"
            else:
                return {"regime": "SKIP", "reason": "Contradicción precio/tendencia"}
        # BOLLINGER
        elif regime == "BOLLINGER":
            # Si el precio está por debajo de la media móvil, es LONG
            if current_close < current_sma:
                direction = "LONG"
            # Si el precio está por encima de la media móvil, es SHORT
            elif current_close > current_sma:
                direction = "SHORT"
            else:
                return {"regime": "SKIP", "reason": "Precio en media"}
        # Retorna el régimen y la dirección permitida
        return {
            "regime": regime,
            "allowed_direction": direction,
            "atr": current_atr,
            "close": current_close
        }