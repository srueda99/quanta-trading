import pandas as pd
from datetime import datetime, timedelta, timezone
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestQuoteRequest, StockBarsRequest
from alpaca.data.enums import DataFeed
from alpaca.data.timeframe import TimeFrame
from account import Account

class Monitor:
    # FUNCTION - De inicio para establecer la conexión con el cliente de datos
    def __init__(self, api_key, secret_key):
        # Abre la conexión con el cliente de datos
        self.data_client = StockHistoricalDataClient(api_key, secret_key)

    # FUNCTION - Para obtener los valores de cotización en tiempo real (Spread)
    def get_quote(self, symbol):
        try:
            quote_request = StockLatestQuoteRequest(symbol_or_symbols=symbol)
            latest_quote = self.data_client.get_stock_latest_quote(quote_request)
            ask_price = latest_quote[symbol].ask_price
            bid_price = latest_quote[symbol].bid_price
            spread = round(ask_price - bid_price, 4)
            # Imprime y devuelve los valores en un diccionario
            print(f"💲  Cotización de {symbol} | Ask: ${ask_price} | Bid: ${bid_price} | Spread: ${spread}")
            return {
                "ask": ask_price,
                "bid": bid_price,
                "spread": spread
            }
        except Exception as e:
            print(f"\n❌  Error capturando cotización de {symbol}: {e}\n")
            return None

    # FUNCTION - Para descargar el historial de velas y convertirlo en DataFrame
    def get_historical_bars(self, symbol, days_back=1, timeframe=TimeFrame.Minute):
        try:
            # Calcula la ventana de tiempo
            end_time = datetime.now(timezone.utc)
            # Por defecto se descargan los datos de un día atrás
            start_time = end_time - timedelta(days=days_back)
            # Se prepara la petición de datos históricos
            request_params = StockBarsRequest(
                symbol_or_symbols=symbol,
                timeframe=timeframe,
                start=start_time,
                end=end_time,
                feed=DataFeed.IEX
            )
            # Se obtienen los datos de Alpaca
            bars = self.data_client.get_stock_bars(request_params)
            # Convierte la respuesta directamente a Pandas DataFrame
            df = bars.df
            if not df.empty:
                # Se parsea el índice para que sea más fácil de leer
                df = df.reset_index(level=0)
            # Imprime y devuelve el DataFrame
            print(f"📊  Historial descargado para {symbol}: {len(df)} velas de 1 minuto.")
            return df
        except Exception as e:
            print(f"\n❌  Error descargando historial de {symbol}: {e}\n")
            return pd.DataFrame()