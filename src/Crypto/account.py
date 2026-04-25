import os
import ccxt
from dotenv import load_dotenv

class Account:
    """
    Clase encargada de gestionar la conexión con el exchange y obtener los datos de la cuenta.
    """
    # FUNCTION - De inicio para obtener las variables y establecer la conexión
    def __init__(self):
        # Se cargan credenciales al instanciar la clase
        load_dotenv()
        self.api_key = os.getenv('BYBIT_API_KEY')
        self.secret_key = os.getenv('BYBIT_SECRET_KEY')
        if not self.api_key or not self.secret_key:
            raise ValueError("❌  Faltan credenciales de Bybit en el archivo .env")
        # Verifica si el entorno de simulación está activo
        self.testnet = os.getenv('BYBIT_TESTNET', 'True') == 'True'
        # Abre la conexión con el cliente de Bybit vía CCXT
        self.exchange = ccxt.bybit({
            'apiKey': self.api_key,
            'secret': self.secret_key,
            'enableRateLimit': True,
            'options': {
                'defaultType': 'future',
                'accountType': 'UNIFIED',
                'recvWindow': 10000
            }
        })
        # Activa el entorno de simulación si así está configurado
        self.exchange.set_sandbox_mode(self.testnet)
        # Se asegura que la cuenta esté en modo one-way
        try:
            self.exchange.set_position_mode(hedged=False)
        except Exception:
            pass

    # FUNCTION - Para obtener los datos relevantes de la cuenta
    def account_details(self):
        try:
            # Se obtienen los balances de la cuenta
            balance = self.exchange.fetch_balance({'type': 'unified'})
            # Obtiene el total de USDT
            usdt_balance = balance.get('USDT', {})
            total_cash = float(usdt_balance.get('total') or 0.0)
            # Extrae el margen real disponible desde la respuesta de Bybit UTA
            try:
                raw_info = balance['info']['result']['list'][0]
                free_cash = float(raw_info.get('totalAvailableBalance', 0.0))
                used_margin = float(raw_info.get('totalInitialMargin', 0.0))
            except (KeyError, IndexError):
                # Fallback por si la estructura cambia
                free_cash = float(usdt_balance.get('free') or 0.0)
                used_margin = float(usdt_balance.get('used') or 0.0)
            # Imprime los datos de la cuenta
            print("\n✅  Conexión Exitosa con Bybit")
            print(f"✔   Entorno: {'Testnet (Simulación)' if self.testnet else 'Mainnet (Dinero Real)'}")
            print(f"✔   USDT Total (Balance): ${total_cash:,.2f}")
            print(f"✔   USDT Disponible (Poder de Compra): ${free_cash:,.2f}")
            print(f"✔   USDT En Uso (Margen Ocupado): ${used_margin:,.2f}\n")
            # Retorna el objeto completo
            return {
                "total": total_cash,
                "free": free_cash,
                "used": used_margin
            }
        except ccxt.AuthenticationError as e:
            print(f"\n❌  Error de Autenticación con Bybit (Revisa tus API Keys): {e}\n")
            return None
        except Exception as e:
            print(f"\n❌  Error al conectar con Bybit: {e}\n")
            return None
