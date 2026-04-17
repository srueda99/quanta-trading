import os
import ccxt
from dotenv import load_dotenv

class Account:
    # FUNCTION - De inicio para obtener las variables y establecer la conexión
    def __init__(self):
        # Se cargan credenciales al instanciar la clase
        load_dotenv()
        self.api_key = os.getenv('BYBIT_API_KEY')
        self.secret_key = os.getenv('BYBIT_SECRET_KEY')
        # Verifica si el entorno de simulación está activo
        self.testnet = os.getenv('BYBIT_TESTNET', 'True') == 'True'
        # Abre la conexión con el cliente de Bybit vía CCXT
        self.exchange = ccxt.bybit({
            'apiKey': self.api_key,
            'secret': self.secret_key,
            'enableRateLimit': True,
            'options': {
                'defaultType': 'future',
                'accountType': 'UNIFIED'
            }
        })
        # Activa el entorno de simulación si así está configurado
        self.exchange.set_sandbox_mode(self.testnet)

    # FUNCTION - Para obtener los datos relevantes de la cuenta
    def account_details(self):
        try:
            # Se obtienen los balances de la cuenta
            balance = self.exchange.fetch_balance({'type': 'UNIFIED'})
            # En futuros de Bybit, el saldo base suele ser USDT
            usdt_balance = balance.get('USDT', {})
            free_cash = usdt_balance.get('free', 0.0)
            total_cash = usdt_balance.get('total', 0.0)
            used_margin = usdt_balance.get('used', 0.0)
            # Imprime los datos de la cuenta
            print("\n✅  Conexión Exitosa con Bybit")
            print(f"✔  Entorno: {'Testnet (Simulación)' if self.testnet else 'Mainnet (Dinero Real)'}")
            print(f"✔  USDT Total (Balance): ${total_cash:,.2f}")
            print(f"✔  USDT Disponible (Margen Libre): ${free_cash:,.2f}")
            print(f"✔  USDT En Uso (Margen Ocupado): ${used_margin:,.2f}\n")
            # Retorna el objeto completo
            return balance 
            
        except ccxt.AuthenticationError as e:
            print(f"\n❌  Error de Autenticación con Bybit (Revisa tus API Keys): {e}\n")
            return None
        except Exception as e:
            print(f"\n❌  Error al conectar con Bybit: {e}\n")
            return None
