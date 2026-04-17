import ccxt
import pandas as pd

class Monitor:
    def __init__(self, exchange_id, api_key, secret_key, testnet=True):
        # Inicializa dinámicamente el exchange
        exchange_class = getattr(ccxt, exchange_id)
        self.exchange = exchange_class({
            'apiKey': api_key,
            'secret': secret_key,
            'enableRateLimit': True,
            'options': {'defaultType': 'future'}
        })
        # Activa el entorno de simulación si así está configurado
        self.exchange.set_sandbox_mode(testnet)

    def get_historical_bars(self, symbol, timeframe='15m', limit=50):
        try:
            # Se obtiene el historial de velas en forma de matriz
            ohlcv = self.exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
            # Se convierte la matriz en un DataFrame
            df = pd.DataFrame(ohlcv, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
            # Se convierte el timestamp de milisegundos a fecha legible
            df = df.assign(timestamp=pd.to_datetime(df['timestamp'], unit='ms'))
            return df
        except Exception as e:
            print(f"❌  Error descargando velas de {symbol}: {e}")
            return pd.DataFrame()
