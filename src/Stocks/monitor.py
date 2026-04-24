import re
import pandas as pd
from datetime import datetime, timedelta, timezone
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestQuoteRequest, StockBarsRequest
from alpaca.data.enums import DataFeed
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from account import Account

class Monitor:
    # FUNCTION - De inicio para establecer la conexión con el cliente de datos
    def __init__(self, api_key, secret_key):
        # Abre la conexión con el cliente de datos
        self.data_client = StockHistoricalDataClient(api_key, secret_key)

    # FUNCTION - Para convertir el timeframe
    def _parse_timeframe(self, timeframe_str: str) -> TimeFrame:
        """
        Converts strings like:
        - '1Min'
        - '15Min'
        - '1Day'
        - '1Hour'
        into Alpaca TimeFrame objects.
        """
        tf = timeframe_str.strip()
        # Usa Regex para capturar el número y la unidad de tiempo
        match = re.fullmatch(r"(\d+)\s*([A-Za-z]+)", tf)
        if not match:
            raise ValueError(f"Invalid timeframe format: {timeframe_str}")
        amount = int(match.group(1))
        unit_str = match.group(2).lower()
        # Convierte el número y la unidad de tiempo a TimeFrame
        if unit_str in ("min", "mins", "minute", "minutes", "m"):
            return TimeFrame(amount=amount, unit=TimeFrameUnit.Minute)
        elif unit_str in ("hour", "hours", "h"):
            return TimeFrame(amount=amount, unit=TimeFrameUnit.Hour)
        elif unit_str in ("day", "days", "d"):
            return TimeFrame(amount=amount, unit=TimeFrameUnit.Day)
        elif unit_str in ("week", "weeks", "w"):
            return TimeFrame(amount=amount, unit=TimeFrameUnit.Week)
        elif unit_str in ("month", "months", "mth"):
            return TimeFrame(amount=amount, unit=TimeFrameUnit.Month)
        raise ValueError(f"Timeframe unit not supported: {timeframe_str}")

    # FUNCTION - Para obtener los valores de cotización en tiempo real (Spread)
    def get_quote(self, symbol):
        try:
            quote_request = StockLatestQuoteRequest(symbol_or_symbols=symbol)
            latest_quote = self.data_client.get_stock_latest_quote(quote_request)
            ask_price = latest_quote[symbol].ask_price
            bid_price = latest_quote[symbol].bid_price
            spread = round(ask_price - bid_price, 4)
            # Imprime y devuelve los valores en un diccionario
            return {
                "ask": ask_price,
                "bid": bid_price,
                "spread": spread
            }
        except Exception as e:
            print(f"\n❌  Error capturando cotización de {symbol}: {e}\n")
            return None

    # FUNCTION - Para descargar el historial de velas y convertirlo en DataFrame
    def get_historical_bars(self, symbol, days_back=1, timeframe="1Min"):
        try:
            # Calcula la ventana de tiempo
            end_time = datetime.now(timezone.utc)
            # Por defecto se descargan los datos de un día atrás
            start_time = end_time - timedelta(days=days_back)
            # Parsea el timeframe
            timeframe_parsed = self._parse_timeframe(timeframe)
            # Se prepara la petición de datos históricos
            request_params = StockBarsRequest(
                symbol_or_symbols=symbol,
                timeframe=timeframe_parsed,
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
            return df
        except Exception as e:
            print(f"\n❌  Error descargando historial de {symbol}: {e}\n")
            return pd.DataFrame()