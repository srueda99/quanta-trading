import pandas as pd
import time
import random

class Monitor:
    """
    Clase encargada de obtener todos los datos necesarios para el bot.
    """
    # FUNCTION - De inicio para recibir la conexión compartida
    def __init__(self, exchange):
        # Reutiliza el exchange ya autenticado desde Account
        self.exchange = exchange

    # FUNCTION - Para descargar el historial de velas y convertirlo en DataFrame
    def get_historical_bars(self, symbol, timeframe='15m', limit=350):
        try:
            # Duerme un número aleatorio de segundos para evitar rate limits
            time.sleep(random.uniform(0.5, 0.9))
            ohlcv = self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
            # Verificación de datos vacíos
            if not ohlcv:
                print(f"⚠️   Advertencia: No se recibieron datos para {symbol}.")
                return pd.DataFrame()
            # Verificación de datos insuficientes para EMA 200
            if len(ohlcv) < 200:
                print(f"⚠️   {symbol}: Datos insuficientes ({len(ohlcv)} velas, mínimo 200).")
                return pd.DataFrame()
            # Conversión a DataFrame
            df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
            df = df.assign(timestamp=pd.to_datetime(df['timestamp'], unit='ms'))
            # Tipos forzados a float para evitar errores con indicadores
            cols_to_float = ['open', 'high', 'low', 'close', 'volume']
            df[cols_to_float] = df[cols_to_float].astype(float)
            # Timestamp como índice para operaciones temporales
            df = df.set_index('timestamp')
            return df
        except Exception as e:
            print(f"❌  Error descargando velas de {symbol}: {e}")
            return pd.DataFrame()