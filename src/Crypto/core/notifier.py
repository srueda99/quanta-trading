import os
import requests

class Notifier:
    """
    Notifica eventos importantes del bot vía Telegram.
    """
    # FUNCTION - De inicio para obtener el bot y chat de Telegram
    def __init__(self):
        self.token = os.getenv('TELEGRAM_BOT_TOKEN')
        self.chat_id = os.getenv('TELEGRAM_CHAT_ID')
        self.enabled = bool(self.token and self.chat_id)
        # Si se pasan las variables de entorno, el bot se activa
        if self.enabled:
            print("📱  Notificaciones Telegram activadas.")
        else:
            print("ℹ️  Notificaciones Telegram desactivadas.")
    
    # FUNCTION - Envía un mensaje a Telegram
    def send(self, message, level="INFO"):
        if not self.enabled:
            return
        try:
            # Construye el mensaje a enviar
            prefix = {
                "INFO": "ℹ️",
                "WARNING": "⚠️",
                "ERROR": "🚨",
                "CIRCUIT_BREAKER_ACTIVE": "🛡️",
                "CIRCUIT_BREAKER_DEACTIVATED": "⚔️",
                "TRADE": "📊",
                "SL": "⭕",
                "TS": "✅"
            }.get(level, "📌")
            full_message = f"{prefix} *Quanta Bot*\n{message}"
            # Envía el mensaje a través de la API
            url = f"https://api.telegram.org/bot{self.token}/sendMessage"
            payload = {
                "chat_id": self.chat_id,
                "text": full_message,
                "parse_mode": "Markdown",
                "disable_web_page_preview": True
            }
            response = requests.post(url, json=payload, timeout=10)
            if response.status_code != 200:
                print(f"⚠️  Telegram API respondió con status {response.status_code}")
        except requests.Timeout:
            print("❌  Timeout enviando notificación a Telegram.")
        except Exception as e:
            # Nunca dejar que un error de notificación interrumpa el trading
            print(f"❌  Error enviando notificación: {e}")
    
    # FUNCTION - Notificación de los trades
    def trade_alert(self, symbol, side, price, strategy, score):
        msg = (
            f"*{side.upper()}* `{symbol}`\n"
            f"*Entrada:* ${price:,.1f}\n"
            f"*Estrategia:* _{strategy}_\n"
            f"*Score:* {score}"
        )
        self.send(msg, level="TRADE")
    
    # FUNCTION - Notificación de los cierres
    def close_alert(self, symbol, result, pnl_usd, pnl_pct):
        msg = (
            f"*{result.upper()}* `{symbol}`\n"
            f"*USD:* {pnl_usd}\n"
            f"*Porcentaje:* {pnl_pct}"
        )
        if result == "SL" or pnl_pct.startswith("-"):
            self.send(msg, level="SL")
        else:
            self.send(msg, level="TS")
    
    # FUNCTION - Notificación de errores
    def error_alert(self, error_msg):
        self.send(f"```\n{error_msg}\n```", level="ERROR")
    
    # FUNCTION - Notificación de circuit breaker
    def circuit_breaker_alert(self, status, reason):
        if status == "ENABLED":
            self.send(f"*CIRCUIT BREAKER ACTIVADO*\n{reason}", level="CIRCUIT_BREAKER_ACTIVE")
        else:
            self.send(f"*CIRCUIT BREAKER DESACTIVADO*\n{reason}", level="CIRCUIT_BREAKER_DEACTIVATED")
