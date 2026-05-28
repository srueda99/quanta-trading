import os
import asyncio
import aiohttp
from datetime import datetime, timezone

class Telegram:
    """
    Notifica eventos de trading e implementa un Listener
    para ejecutar comandos remotos desde Telegram.
    """
    # FUNCTION - De inicio para obtener el bot y chat de Telegram
    def __init__(self, state_manager=None, db_manager=None, circuit_breaker=None, orchestrator=None):
        self.token = os.getenv('TELEGRAM_BOT_TOKEN')
        self.chat_id = os.getenv('TELEGRAM_CHAT_ID')
        # Inicializa las clases externas
        self.state = state_manager
        self.db = db_manager
        self.orchestrator = orchestrator
        self.circuit_breaker = circuit_breaker
        # Variables para el listener de Telegram
        self.last_update_id = 0
        self.session = None
        # Si se pasan las variables de entorno, el bot se activa
        self.enabled = bool(self.token and self.chat_id)
        if self.enabled:
            print("📱 Notificaciones e Interfaz Interactiva de Telegram activadas.")
        else:
            print("ℹ️ Interfaz de Telegram desactivada.")

    # FUNCTION - Inicializa la sesión HTTP asíncrona
    async def init_session(self):
        if self.enabled and not self.session:
            self.session = aiohttp.ClientSession()

    # FUNCTION - Cierra la sesión HTTP al apagar el bot
    async def close(self):
        if self.session:
            await self.session.close()

    # FUNCTION - Envía un mensaje a Telegram
    async def send(self, message, level="INFO"):
        if not self.enabled:
            return
        await self.init_session()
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
                "TS": "✅",
                "COMMANDS": "🤖"
            }.get(level, "📌")
            full_message = f"{prefix} *QUANTA BOT*\n{message}"
            url = f"https://api.telegram.org/bot{self.token}/sendMessage"
            payload = {
                "chat_id": self.chat_id,
                "text": full_message,
                "parse_mode": "Markdown",
                "disable_web_page_preview": True
            }
            async with self.session.post(url, json=payload, timeout=10) as response:
                if response.status != 200:
                    print(f"⚠️   Telegram API respondió con status {response.status}")
        except Exception as e:
            print(f"❌  Error enviando notificación: {e}")

    # FUNCTION - Notificación de los trades
    def trade_alert(self, symbol, side, price, strategy, score):
        msg = (
            f"*{side.upper()}* `{symbol}`\n"
            f"*Entrada:* ${price:,.1f}\n"
            f"*Estrategia:* _{strategy}_\n"
            f"*Score:* {score}"
        )
        asyncio.create_task(self.send(msg, level="TRADE"))

    # FUNCTION - Notificación de los cierres
    def close_alert(self, symbol, result, pnl_usd, pnl_pct):
        msg = (
            f"*{result.upper()}* `{symbol}`\n"
            f"*USD:* {pnl_usd}\n"
            f"*Porcentaje:* {pnl_pct}"
        )
        if result == "SL" or pnl_pct.startswith("-"):
            level = "SL"
        else:
            level = "TS"
        asyncio.create_task(self.send(msg, level=level))

    # FUNCTION - Notificación de errores
    def error_alert(self, error_msg):
        asyncio.create_task(self.send(f"```\n{error_msg}\n```", level="ERROR"))

    # FUNCTION - Notificación de Circuit Breaker
    def circuit_breaker_alert(self, status, reason):
        if status == "ENABLED":
            asyncio.create_task(self.send(f"*CIRCUIT BREAKER ACTIVADO*\n{reason}", level="CIRCUIT_BREAKER_ACTIVE"))
        else:
            asyncio.create_task(self.send(f"*CIRCUIT BREAKER DESACTIVADO*\n{reason}", level="CIRCUIT_BREAKER_DEACTIVATED"))

    # FUNCTION - Inicia el listener de Telegram en segundo plano
    async def start_listener(self):
        if not self.enabled:
            return
        await self.init_session()
        print("📡  Listener de Telegram conectado y escuchando comandos...")
        while True:
            # Se conecta a la API de Telegram y espera 30 segundos a que lleguen mensajes
            try:
                url = f"https://api.telegram.org/bot{self.token}/getUpdates"
                params = {"offset": self.last_update_id + 1, "timeout": 30}
                async with self.session.get(url, params=params, timeout=35) as response:
                    if response.status == 200:
                        data = await response.json()
                        if data.get("ok") and data.get("result"):
                            await self._process_updates(data["result"])
            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"❌  Error en el listener de Telegram: {e}")
                await asyncio.sleep(5)

    # FUNCTION - Procesa los mensajes recibidos
    async def _process_updates(self, updates):
        # Itera sobre cada mensaje recibido
        for update in updates:
            # Obtiene el contenido del mensaje
            self.last_update_id = update["update_id"]
            message = update.get("message")
            # Salta si no hay mensaje o texto
            if not message or "text" not in message:
                continue
            # Obtiene el ID del chat y el texto del mensaje
            from_id = str(message["chat"]["id"])
            text = message["text"].strip()
            # Solo el Chat ID especificado puede ejecutar comandos
            if from_id != str(self.chat_id):
                print(f"🚨  Intento de intrusión detectado desde el Chat ID: {from_id}")
                await self.send(f"*ALERTA DE INTRUSIÓN*\nIntento de intrusión detectado desde el Chat ID: {from_id}", level="ERROR")
                continue
            # Procesamiento de comandos
            if text.startswith("/"):
                await self._handle_command(text)

    # FUNCTION - Procesa los comandos recibidos
    async def _handle_command(self, command):
        # Obtiene el comando
        cmd = command.lower().split()[0]
        # Muestra el texto de ayuda
        if cmd == "/start" or cmd == "/help":
            help_text = (
                "*Comandos de Control*\n\n"
                "`/status` - Ver estado general del sistema\n"
                "`/balance` - Ver balance de cuenta en vivo\n"
                "`/query_strategy` - Ver rendimiento histórico por estrategia\n"
                "`/query_side` - Ver rendimiento histórico por dirección de mercado\n"
                "`/query_symbol` - Ver rendimiento histórico por activo\n"
                "`/query_day` - Ver rendimiento histórico por día de la semana\n"
                "`/stats` - Ver estadísticas generales del bot\n"
                "`/cb_on` - Forzar activación del Circuit Breaker\n"
                "`/cb_off` - Desactivar el Circuit Breaker\n"
                "`/cb_status` - Ver estado del Circuit Breaker\n"
                "`/clean_cooldowns` - Limpiar los cooldowns activos\n"
            )
            await self.send(help_text, level="COMMANDS")
        # Muestra el estado general del bot
        elif cmd == "/status":
            cb_active = await self.state.circuit_breaker_active
            # Obtener y formatear posiciones (reemplazando el sufijo)
            open_pos = await self.state.get_all_open_positions()
            pos_text = ", ".join([k.replace("/USDT:USDT", "") for k in open_pos.keys()]) if open_pos else "Ninguna"
            cooldowns = await self.state.get_all_cooldowns()
            cooldown_text = ", ".join([c.replace("/USDT:USDT", "") for c in cooldowns]) if cooldowns else "Ninguno"
            status_text = (
                f"*Estado de Quanta*\n\n"
                f"*Fecha:* {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC\n"
                f"*Circuit Breaker:* {'🔴 ACTIVADO (Bloqueado)' if cb_active else '🟢 INACTIVO (Operando)'}\n"
                f"*Total posiciones abiertas:* {len(open_pos)} / {self.orchestrator.max_open_positions if self.orchestrator else 'N/A'}\n"
                f"*Posiciones activas:* {pos_text}\n"
                f"*Cooldowns activos:* {cooldown_text}"
            )
            await self.send(status_text, level="COMMANDS")
        # Muestra el balance de la cuenta
        elif cmd == "/balance":
            if self.orchestrator:
                # Usa las variables dinámicas de capital que maneja el orquestador
                bal_text = (
                    f"*Balance de Cuenta*\n\n"
                    f"💰 *Capital Disponible:* ${self.orchestrator.current_available_capital:,.2f} USD\n"
                    f"💰 *Posiciones Activas:* {self.orchestrator.current_open_positions}"
                )
                await self.send(bal_text, level="COMMANDS")
            else:
                await self.send("El Orquestador no está enlazado al Telegram.", level="ERROR")
        # Muestra el rendimiento general del bot
        elif cmd == "/stats":
            if self.db:
                records = await self.db.get_historic_pnl()
                if not records:
                    await self.send("No se encontraron trades cerrados en la base de datos.", level="INFO")
                    return
                history_text = "*Ganancia/Pérdida Total*\n\n"
                for r in records:
                    emoji = "🟢" if r['usd'] >= 0 else "🔴"
                    history_text += f"{emoji} *TOTAL*: ${r['usd']:.2f}\n"
                await self.send(history_text, level="COMMANDS")
            else:
                await self.send("Base de datos no enlazada.", level="ERROR")
        # Muestra el rendimiento por estrategia
        elif cmd == "/query_strategy":
            if self.db:
                records = await self.db.get_strategy_pnl()
                if not records:
                    await self.send("No se encontraron trades cerrados en la base de datos.", level="INFO")
                    return
                history_text = "*Resumen de Rendimiento por Estrategia*\n\n"
                for r in records:
                    strat = r['strategy'].replace('_', ' ')
                    emoji = "🟢" if r['usd'] >= 0 else "🔴"
                    history_text += f"{emoji} *{strat}* | ${r['usd']:.2f}\n"
                await self.send(history_text, level="COMMANDS")
            else:
                await self.send("Base de datos no enlazada.", level="ERROR")
        # Muestra el rendimiento por dirección de mercado
        elif cmd == "/query_side":
            if self.db:
                records = await self.db.get_side_pnl()
                if not records:
                    await self.send("No se encontraron trades cerrados en la base de datos.", level="INFO")
                    return
                history_text = "*Resumen de Rendimiento por Dirección de Mercado*\n\n"
                for r in records:
                    direction = r['side'].upper()
                    emoji = "🟢" if r['usd'] >= 0 else "🔴"
                    history_text += f"{emoji} *{direction}* | ${r['usd']:.2f}\n"
                await self.send(history_text, level="COMMANDS")
            else:
                await self.send("Base de datos no enlazada.", level="ERROR")
        # Muestra el rendimiento por activo
        elif cmd == "/query_symbol":
            if self.db:
                records = await self.db.get_symbol_pnl()
                if not records:
                    await self.send("No se encontraron trades cerrados en la base de datos.", level="INFO")
                    return
                history_text = "*Resumen de Rendimiento por Activo*\n\n"
                for r in records:
                    symbol = r['symbol']
                    emoji = "🟢" if r['usd'] >= 0 else "🔴"
                    history_text += f"{emoji} *{symbol}* | ${r['usd']:.2f}\n"
                await self.send(history_text, level="COMMANDS")
            else:
                await self.send("Base de datos no enlazada.", level="ERROR")
        # Muestra el rendimiento por día de la semana
        elif cmd == "/query_day":
            if self.db:
                records = await self.db.get_day_pnl()
                if not records:
                    await self.send("No se encontraron trades cerrados en la base de datos.", level="INFO")
                    return
                history_text = "*Resumen de Rendimiento por Día de la Semana*\n\n"
                for r in records:
                    day = r['day_week']
                    emoji = "🟢" if r['usd'] >= 0 else "🔴"
                    history_text += f"{emoji} *{day}* | ${r['usd']:.2f}\n"
                await self.send(history_text, level="COMMANDS")
            else:
                await self.send("Base de datos no enlazada.", level="ERROR")
        # Muestra el estado del Circuit Breaker
        elif cmd == "/cb_status":
            cb_data = await self.circuit_breaker.get_status()
            cb_reason = cb_data.get('reason', 'N/A') if cb_data.get('reason', 'N/A') is not None else "N/A"
            cb_status_text = (
                f"*Estado del Circuit Breaker*\n\n"
                f"*Circuit Breaker:* {'🔴 ACTIVADO (Bloqueado)' if cb_data['tripped'] else '🟢 INACTIVO (Operando)'}\n"
                f"*Razón:* {cb_reason}\n"
                f"*Pérdidas consecutivas actuales:* {cb_data.get('consecutive_losses', '0')}\n"
                f"*Pérdida acumulada diaria:* {cb_data.get('daily_pnl_pct', '0'):.2f}%"
            )
            await self.send(cb_status_text, level="COMMANDS")
        # Activa el Circuit Breaker
        elif cmd == "/cb_on":
            await self.state.activate_circuit_breaker(True)
            await self.send("*Circuit Breaker activado manualmente.*\nEl bot no abrirá más posiciones.", level="COMMANDS")
            self.circuit_breaker.trip_reason = "Activado manualmente"
            print("🛟  CIRCUIT BREAKER ACTIVADO MANUALMENTE")
        # Desactiva el Circuit Breaker
        elif cmd == "/cb_off":
            await self.state.activate_circuit_breaker(False)
            await self.send("*Circuit Breaker desactivado manualmente.*\nEl bot reanuda operaciones.", level="COMMANDS")
            self.circuit_breaker.trip_reason = None
            print("♻️  CIRCUIT BREAKER DESACTIVADO MANUALMENTE")
        # Limpia los cooldowns activos
        elif cmd == "/clean_cooldowns":
            await self.state.clean_cooldowns()
            await self.send("*Cooldowns limpiados manualmente.*\nEl bot reanuda operaciones.", level="COMMANDS")
            print("♻️  COOLDOWNS LIMPIADOS MANUALMENTE")
        # Comandos no reconocidos    
        else:
            await self.send("*Comando no reconocido.*\nUsa `/help` para ver la lista.", level="COMMANDS")