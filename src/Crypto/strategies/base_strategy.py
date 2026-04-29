from abc import ABC, abstractmethod

class BaseStrategy(ABC):
    def __init__(self, symbol):
        self.symbol = symbol

    @abstractmethod
    def generate_signal(self, data):
        """
        Función fija para todas las estrategias.
        Retorno 1: 1 (Compra), -1 (Venta Corta), o 0 (Esperar).
        Retorno 2: Convicción de la señal (0 a 10).
        Retorno 3: RSI Para ser guardado en los logs.
        Retorno 4: Nota adicional.
        """
        pass
