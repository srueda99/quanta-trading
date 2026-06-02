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
        self.atr_factor_bollinger = config['strategy_parameters']['atr_filter']['atr_factor_bollinger']
        self.atr_factor_momentum = config['strategy_parameters']['atr_filter']['atr_factor_momentum']
        # Parámetros de EMA
        self.ema_window = config['strategy_parameters']['ema_trend']['window']
        self.min_slope_momentum = config['strategy_parameters']['ema_trend']['min_slope_momentum']
        self.max_slope_bollinger = config['strategy_parameters']['ema_trend']['max_slope_bollinger']
        self.slope_lookback = config['strategy_parameters']['ema_trend']['slope_lookback']
        # Parámetros de ADX
        self.adx_window = config['strategy_parameters']['adx']['window']
        self.min_adx_momentum = config['strategy_parameters']['adx']['min_adx_momentum']
        self.min_adx_bollinger = config['strategy_parameters']['adx']['min_adx_bollinger']
        self.max_adx_bollinger = config['strategy_parameters']['adx']['max_adx_bollinger']
        # Parámetros de Volumen
        self.vol_window = config['strategy_parameters']['regime']['vol_window']
        self.rvol_expansion = config['strategy_parameters']['regime']['rvol_expansion']
        self.rvol_compression = config['strategy_parameters']['regime']['rvol_compression']
        self.rvol_max = config['strategy_parameters']['regime']['rvol_max']
        self.rvol_min = config['strategy_parameters']['regime']['rvol_min']
        # Parámetros de RSI
        self.rsi_window = config['strategy_parameters']['rsi']['window']
        # Umbrales de aceptación
        self.threshold_momentum = config['strategy_parameters']['thresholds']['momentum_breakout']
        self.threshold_bollinger = config['strategy_parameters']['thresholds']['bollinger_reversion']
        self.penalty_momentum = 16 - self.threshold_momentum + 1
        self.penalty_bollinger = 16 - self.threshold_bollinger + 1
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
        tr = pd.DataFrame({'tr1': tr1, 'tr2': tr2, 'tr3': tr3}).max(axis=1)
        atr = tr.ewm(alpha=1/self.atr_window, adjust=False).mean()
        # Cálculo de EMA
        ema_macro = df['close'].ewm(span=self.ema_window, adjust=False).mean()
        sma_mid = df['close'].rolling(window=20).mean()
        # Cálculo de Volumen
        vol_avg = df['volume'].rolling(window=self.vol_window).mean()
        rvol = np.where(vol_avg == 0, 0, df['volume'] / vol_avg)
        # Cálculo de RSI
        delta = df['close'].diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        ema_gain = gain.ewm(alpha=1/self.rsi_window, adjust=False).mean()
        ema_loss = loss.ewm(alpha=1/self.rsi_window, adjust=False).mean()
        rs = ema_gain / (ema_loss + 1e-10)
        rsi = 100 - (100 / (1 + rs))
        # Cálculo de ADX
        up_move = df['high'] - df['high'].shift(1)
        down_move = df['low'].shift(1) - df['low']
        plus_dm = pd.Series(np.where((up_move > down_move) & (up_move > 0), up_move, 0.0), index=df.index)
        minus_dm = pd.Series(np.where((down_move > up_move) & (down_move > 0), down_move, 0.0), index=df.index)
        tr_rma = tr.ewm(alpha=1/self.adx_window, adjust=False).mean()
        plus_dm_rma = plus_dm.ewm(alpha=1/self.adx_window, adjust=False).mean()
        minus_dm_rma = minus_dm.ewm(alpha=1/self.adx_window, adjust=False).mean()
        plus_di = 100 * (plus_dm_rma / tr_rma)
        minus_di = 100 * (minus_dm_rma / tr_rma)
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
            rsi=rsi,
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
        current_atr_avg_pct = current_atr_avg / current_close
        current_rvol = df['rvol'].iloc[current_idx]
        current_rsi = df['rsi'].iloc[current_idx]
        current_ema = df['ema_macro'].iloc[current_idx]
        prev_ema = df['ema_macro'].iloc[prev_idx]
        current_sma = df['sma_mid'].iloc[current_idx]
        current_adx = df['adx'].iloc[current_idx]
        # Cálculo de la pendiente real de la Media Móvil
        ema_slope = (current_ema - prev_ema) / prev_ema
        # Formato de respuesta
        response = {
            "regime": "SKIP",
            "score": 0,
            "allowed_direction": "UNDEFINED",
            "adx": current_adx,
            "atr": current_atr,
            "atr_pct": current_atr_pct,
            "atr_avg": current_atr_avg,
            "atr_avg_pct": current_atr_avg_pct,
            "rvol": current_rvol,
            "ema_slope": ema_slope,
            "rsi": current_rsi,
            "close": current_close,
            "reason": ""
        }
        # Filtro base de volatilidad
        if current_atr_pct > self.max_atr_pct:
            response["reason"] = f"Volatilidad extrema ({current_atr_pct:.4f})"
            return response
        if current_atr_pct < self.min_atr_pct:
            response["reason"] = f"Mercado muerto ({current_atr_pct:.4f})"
            return response
        # SISTEMA DE PUNTUACIÓN PARA EL ANÁLISIS DE REGÍMENES
        momentum_score = 0
        bollinger_score = 0
        final_score = 0
        # -----------------
        # Criterio de ADX 
        # -----------------
        # MOMENTUM
        if current_adx >= self.min_adx_momentum * 1.6:
            momentum_score += 5  # Tren Bala
        elif current_adx >= self.min_adx_momentum * 1.3:
            momentum_score += 3  # Tendencia fuerte
        elif current_adx >= self.min_adx_momentum:
            momentum_score += 1  # Tendencia establecida
        elif current_adx <= self.min_adx_bollinger:
            momentum_score -= self.penalty_momentum # Inoperable en Momentum
        # BOLLINGER
        if current_adx <= self.min_adx_bollinger / 1.6:
            bollinger_score += 3 # Mercado plano
        elif current_adx <= self.min_adx_bollinger / 1.3:
            bollinger_score += 2 # Lateralidad clara
        elif current_adx <= self.min_adx_bollinger:
            bollinger_score += 1 # Rango ancho
        elif current_adx >= self.max_adx_bollinger:
            bollinger_score -= self.penalty_bollinger # Inoperable en Bollinger

        # -----------------
        # Criterio de volumen
        # -----------------
        # MOMENTUM
        if current_rvol >= self.rvol_expansion * 3:
            momentum_score += 5 # Volumen institucional
        elif current_rvol >= self.rvol_expansion * 2:
            momentum_score += 3 # Volumen muy alto
        elif current_rvol >= self.rvol_expansion:
            momentum_score += 1 # Volumen alto
        elif current_rvol < self.rvol_compression:
            momentum_score -= self.penalty_momentum # Inoperable en Momentum
        elif current_rvol > self.rvol_max:
            momentum_score -= self.penalty_momentum # Tendencia agotada
        # BOLLINGER
        if current_rvol <= self.rvol_compression / 1.6:
            bollinger_score += 5 # Volumen muy bajo
        elif current_rvol <= self.rvol_compression / 1.3:
            bollinger_score += 3 # Volumen bajo
        elif current_rvol <= self.rvol_compression:
            bollinger_score += 1 # Volumen normal
        elif current_rvol > self.rvol_expansion:
            bollinger_score -= self.penalty_bollinger # Inoperable en Bollinger
        elif current_rvol < self.rvol_min:
            bollinger_score -= self.penalty_bollinger # Mercado muerto

        # -----------------
        # Criterio de ATR
        # -----------------
        # MOMENTUM
        if current_atr > current_atr_avg * (self.atr_factor_momentum * 1.6):
            momentum_score += 3 # Volatilidad extrema
        elif current_atr > current_atr_avg * (self.atr_factor_momentum * 1.3):
            momentum_score += 2 # Volatilidad alta
        elif current_atr > current_atr_avg * self.atr_factor_momentum:
            momentum_score += 1 # Volatilidad normal
        elif current_atr < current_atr_avg / (self.atr_factor_momentum + 0.1):
            momentum_score -= self.penalty_momentum # Inoperable en Momentum
        # BOLLINGER
        if current_atr <= current_atr_avg * (self.atr_factor_bollinger / 1.6):
            bollinger_score += 5 # Volatilidad muy baja
        elif current_atr <= current_atr_avg * (self.atr_factor_bollinger / 1.3):
            bollinger_score += 3 # Volatilidad baja
        elif current_atr <= current_atr_avg * self.atr_factor_bollinger:
            bollinger_score += 1 # Volatilidad leve
        elif current_atr > current_atr_avg * (self.atr_factor_bollinger + 0.05):
            bollinger_score -= self.penalty_bollinger # Inoperable en Bollinger

        # -----------------
        # Criterio de EMA
        # -----------------
        # MOMENTUM
        if abs(ema_slope) >= self.min_slope_momentum * 1.6:
            momentum_score += 3 # Pendiente extrema
        elif abs(ema_slope) >= self.min_slope_momentum * 1.3:
            momentum_score += 2 # Pendiente alta
        elif abs(ema_slope) >= self.min_slope_momentum:
            momentum_score += 1 # Pendiente normal
        # BOLLINGER
        if abs(ema_slope) <= self.max_slope_bollinger / 1.6:
            bollinger_score += 3 # Pendiente casi nula
        elif abs(ema_slope) <= self.max_slope_bollinger / 1.3:
            bollinger_score += 2 # Pendiente muy leve
        elif abs(ema_slope) <= self.max_slope_bollinger:
            bollinger_score += 1 # Pendiente leve

        # Inicializa los valores por defecto
        momentum_score = max(momentum_score,0)
        bollinger_score = max(bollinger_score,0)
        regime = "SKIP"
        reason = f"MOM: {momentum_score}/16 | BOL: {bollinger_score}/16 | ADX: {current_adx:.1f} | RVOL: {current_rvol:.1f} | ATR/ATR_AVG: {current_atr/current_atr_avg:.2f} | EMA_SLOPE: {abs(ema_slope):.4f}"
        # Revisa si alguna gana con y supera su umbral
        if momentum_score >= self.threshold_momentum and momentum_score > bollinger_score:
            regime = "MOMENTUM"
            final_score = momentum_score
        elif bollinger_score >= self.threshold_bollinger and bollinger_score > momentum_score:
            regime = "BOLLINGER"
            final_score = bollinger_score
        else:
            response["reason"] = f"Zona gris: {reason}"
            return response
        # Dirección permitida
        direction = None
        # MOMENTUM
        if regime == "MOMENTUM":
            # Si el precio está por encima de la EMA y la pendiente es positiva, es LONG
            if current_close > current_ema and ema_slope > 0:
                direction = "LONG"
            # Si el precio está por debajo de la EMA y la pendiente es negativa, es SHORT
            elif current_close < current_ema and ema_slope < 0:
                direction = "SHORT"
            else:
                response["reason"] = f"Contradicción precio/tendencia"
                return response
        # BOLLINGER
        elif regime == "BOLLINGER":
            # Si el precio está por debajo de la media móvil, es LONG
            if current_close < current_sma:
                direction = "LONG"
            # Si el precio está por encima de la media móvil, es SHORT
            elif current_close > current_sma:
                # Verifica si hay una macrotendencia bajista
                if (current_close < current_ema) or (ema_slope < 0) or (current_sma < current_ema):
                    direction = "SHORT"
                else:
                    response["reason"] = f"Macrotendencia alcista en zona de reversión"
                    return response
            else:
                response["reason"] = f"Precio en la media móvil"
                return response
        # Retorna el régimen y la dirección permitida
        response["regime"] = regime
        response["allowed_direction"] = direction
        response["score"] = final_score
        response["reason"] = reason
        return response