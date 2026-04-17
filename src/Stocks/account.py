import os
from dotenv import load_dotenv
from alpaca.trading.client import TradingClient

class Account:
    # FUNCTION - De inicio para obtener las variables y establecer la conexión
    def __init__(self):
        # Se cargan credenciales al instanciar la clase
        load_dotenv()
        self.api_key = os.getenv('ALPACA_API_KEY')
        self.secret_key = os.getenv('ALPACA_SECRET_KEY')
        self.paper_trading = os.getenv('ALPACA_PAPER', 'True') == 'True'
        # Abre la conexión con el cliente de operaciones
        self.trading_client = TradingClient(self.api_key, self.secret_key, paper=self.paper_trading)

    # FUNCTION - Para obtener los datos relevantes de la cuenta
    def account_details(self):
        try:
            # Se obtienen los datos de la cuenta y se guardan en el objeto
            account = self.trading_client.get_account()
            # Advierte si la cuenta está bloqueada
            if account.trading_blocked:
                print("⚠️  ADVERTENCIA: La cuenta tiene el trading bloqueado.")
            # Imprime los datos de la cuenta
            print("\n✅  Conexión Exitosa con Alpaca")
            print(f"✔  Entorno: {'Paper Trading (Simulación)' if self.paper_trading else 'Live (Dinero Real)'}")
            print(f"✔  ID de Cuenta: {account.account_number}")
            print(f"✔  Poder de Compra: ${float(account.buying_power):,.2f}")
            print(f"✔  Efectivo Disponible: ${float(account.cash):,.2f}")
            print(f"✔  Estado de la cuenta: {account.status}\n")
            # Retorna el objeto
            return account 
        except Exception as e:
            print(f"\n❌  Error al conectar con Alpaca: {e}\n")
            return None
