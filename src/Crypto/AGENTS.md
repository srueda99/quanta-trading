# CryptoBot Orchestrator - Arquitectura y Flujo

Este documento describe la estructura del proyecto, el flujo de ejecución, los algoritmos centrales y la gestión de riesgo del bot de trading de criptomonedas ubicado en `src/Crypto/`. Sirve de referencia rápida para comprender cómo interactúan todos los módulos sin necesidad de releer el código completo.

---

## 1. Estructura del Directorio

```text
src/Crypto/
├── GEMINI.md                        # Este archivo de referencia rápida
├── main.py                          # El cerebro (CryptoOrchestrator) y bucle principal
├── config.json                      # Configuración de símbolos, estrategia y riesgo
├── account.py                       # Conexión con Bybit (CCXT) y balance de cuenta
├── monitor.py                       # Obtención de velas históricas (K-lines)
├── Dockerfile & .dockerignore       # Configuración de contenedorización para producción
├── requirements.txt                 # Dependencias del sistema (ccxt, redis, databases, asyncpg, etc.)
│
├── core/                            # Microservicios Core (Lógica de Soporte)
│   ├── market_analyzer.py           # Filtros técnicos, pendiente EMA, ADX, RSI y detección de régimen
│   ├── state_manager.py             # Almacenamiento rápido en Redis (Posiciones abiertas, Cooldowns, Candle Exposure)
│   ├── risk_manager.py              # Position Sizing, implementador de Trailing Stop y Stop Loss basado en ATR
│   ├── circuit_breaker.py           # Control de pérdidas diarias y de fin de semana (solo-cierre si se activa)
│   ├── database_manager.py          # Conexión asíncrona a PostgreSQL para persistir métricas de mercado y operaciones
│   └── telegram.py                  # Notificaciones interactivas y comandos en tiempo real por Telegram
│
└── strategies/                      # Generación de Señales de Compra/Venta
    ├── base_strategy.py             # Clase abstracta base
    ├── momentum_breakout.py         # Estrategia de Momentum en Breakouts con peso de RSI y ATR
    └── bollinger.py                 # Estrategia de Reversión en Bandas de Bollinger
```

---

## 2. Flujo de Ejecución por Ciclo (`run_cycle`)

Cada ciclo de mercado se ejecuta periódicamente (definido en `config.json` por `sleep_interval_seconds`) y sigue estos pasos:

1. **Latido (Heartbeat):** Actualiza un archivo `heartbeat.txt` para el healthcheck de Docker.
2. **Preparar Snapshot:** Consulta a `StateManager` para saber si acaba de cerrar una vela (p.ej. de 15m) para tomar un snapshot técnico y permitir nuevas entradas.
3. **Circuit Breaker:** Consulta balances en Bybit y actualiza el equity total. Verifica si se han alcanzado los límites de pérdidas diarias o si es viernes por la tarde (Liquidación de Fin de Semana). Si se activa el Circuit Breaker, el bot entra en **modo solo-cierre** de posiciones.
4. **Auditoría de Posiciones (Sincronización):** Obtiene las posiciones abiertas reales de Bybit y las compara con el estado local en Redis.
   - Si una posición ya no existe en Bybit pero sigue registrada localmente, asume que tocó el Stop Loss real y limpia el estado local activando el cooldown.
   - Si hay posiciones huérfanas en el exchange que no están registradas, las sincroniza como "Orphan/Manual" para gestionarlas.
5. **Gestionar Salidas (`manage_open_positions`):** Para cada posición abierta, evalúa su PnL actual y el PnL máximo que ha tenido (guardado en Redis). Llama a `RiskManager.evaluate_exit_conditions` para decidir si se debe aplicar un cierre por **Stop Loss de Emergencia (SL)** o **Trailing Stop Dinámico (TS)**.
6. **Filtro de Posiciones Máximas:** Si se alcanza el límite total de posiciones (`max_open_positions`), aborta el análisis de entradas.
7. **Análisis de Nuevas Entradas (Solo en nueva vela):**
   - Ejecuta un análisis concurrente controlado (máximo 3 activos a la vez con un semáforo asíncrono).
   - Para cada criptoactivos en `config.json`, obtiene las velas mediante `Monitor`.
   - `MarketAnalyzer` evalúa el régimen actual del activo (`MOMENTUM`, `BOLLINGER`, o `SKIP`).
   - Envía los datos a la estrategia correspondiente (`MomentumBreakout` o `BollingerReversion`) para generar una señal (-10 a 10).
   - Registra métricas de mercado y de régimen en la base de datos PostgreSQL.
8. **Ejecución de Órdenes:** Si el puntaje absoluto supera el umbral de convicción:
   - Se aplican filtros de sobreexposición (máximo por estrategia, o si ya hay trades activos en esa dirección dentro de la misma vela).
   - Se calculan el tamaño y el Stop Loss dinámico en `RiskManager`.
   - Si se supera el margen y los controles de pérdida permitida, se envía una orden de mercado al exchange mediante `Account` con el Stop Loss inicial parametrizado directamente en Bybit.
   - Registra la entrada del trade en Redis, PostgreSQL, logs locales CSV y envía una alerta detallada por Telegram.

---

## 3. Lógica Clave de Gestión de Riesgo (RiskManager)

### A. Entrada (`calculate_entry_params`)

1. **Riesgo Fijo:** Define el riesgo máximo de capital en USDT en base al `risk_pct_per_trade` (generalmente 1%) y la escala de convicción del trade (entre 10% y 100% de la pérdida máxima permitida).
2. **Distancia de Stop Loss basado en ATR:**
   $$\text{sl\_distance} = \text{ATR} \times \text{sl\_atr\_multiplier}$$
   Definiendo el precio del Stop Loss (`sl_price`) por debajo (Long) o por arriba (Short) del precio actual a esa distancia.
3. **Tamaño de Posición (Position Sizing):**
   $$\text{quantity} = \frac{\text{Riesgo en USDT}}{\text{sl\_distance}}$$
4. **Parámetros de Trailing Stop:** Retorna los valores porcentuales del Trailing Stop que se calcularon al entrar, basados puramente en la volatilidad (ATR) en ese momento:
   - Activación de TS: `ts_multiplier_activation * (ATR / current_price)`
   - Distancia de TS: `ts_multiplier_distance * (ATR / current_price)`

### B. Salida por Trailing Stop Basado en ATR (`evaluate_exit_conditions`)

Para evitar consultar el ATR de entrada continuamente a la base de datos o APIs de red, se aprovecha de forma matemática la variable registrada al inicio:

$$\text{entry\_atr\_distance\_pct} = \frac{\text{sl\_distance}}{\text{entry\_price}} = \frac{\text{ATR}_{\text{entry}} \times \text{sl\_atr\_multiplier}}{\text{entry\_price}}$$

Despejando el ATR porcentual original ($\text{atr\_pct}$) a partir de este dato guardado en Redis:

$$\text{atr\_pct} = \frac{\text{ATR}_{\text{entry}}}{\text{entry\_price}} = \frac{\text{entry\_atr\_distance\_pct}}{\text{sl\_atr\_multiplier}}$$

A partir de este factor de volatilidad base de entrada, el bot evalúa y aplica de forma dinámica el Trailing Stop en cada tick del mercado:

```python
# Despeje matemático del ATR en términos de porcentaje de entrada
atr_pct = entry_atr_distance_pct / sl_atr_multiplier

# Parámetros del Trailing Stop calculados al vuelo
ts_activation = ts_activation_multiplier * atr_pct
ts_distance = ts_distance_multiplier * atr_pct

# Evaluación del Trailing Stop
if max_pnl_pct >= ts_activation:
    # Se ejecuta el Trailing Stop si el retroceso desde el pico máximo supera la distancia del ATR
    if (max_pnl_pct - current_pnl_pct) >= ts_distance:
        return "TS"
```

---

## 4. Estructura de Claves de Redis (StateManager)

`StateManager` almacena de forma ágil datos temporales necesarios para la orquestación asíncrona:

- **Posiciones Activas:** `crypto:pos:{symbol}`
  - Almacena un JSON estructurado de la operación abierta: `trade_id`, `side`, `entry_price`, `quantity`, `strategy`, `sl_price`, y el crucial `entry_atr_distance_pct`.
- **PnL Máximo Registrado:** `crypto:pnl:{symbol}`
  - Almacena un string simple con el porcentaje de ganancia más alto (`max_pnl_pct`) alcanzado por el activo durante la duración de la posición. Se limpia al cerrar la posición.
- **Cooldown de Activo:** `crypto:cool:{symbol}`
  - Clave temporal con TTL que previene que el bot vuelva a entrar en un activo inmediatamente después de haber cerrado con pérdida (Stop Loss). Evita pérdidas encadenadas por sobre-operación.
- **Bloqueo de Vela (Candle Exposure):** `crypto:exp:{strategy}:{direction}`
  - Bloqueo de 15 minutos que evita sobreexposición al impedir que múltiples monedas entren bajo una misma dirección y estrategia en la misma ventana temporal de velas.
- **Estado de Circuit Breaker:** `crypto:circuit_breaker`
  - Hashmap con datos dinámicos sobre la activación del cortafuegos de pérdidas.

---

## 5. Circuit Breaker y Reglas de Fin de Semana

- **Cortafuegos Diario:** Calcula y valida continuamente el Drawdown diario frente al balance total (`daily_loss_limit_pct`, habitualmente 5%). Si las pérdidas acumuladas en el día (evaluadas en USD) superan este límite, entra en modo **solo-cierre** y desactiva las entradas durante un periodo de reajuste (p.ej. 6 horas).
- **Racha de Pérdidas:** Evalúa si se ha llegado al límite de pérdidas consecutivas (`max_consecutive_losses`) para mitigar rachas desfavorables.
- **Liquidación del Viernes:** Todos los viernes a partir de las **20:50 UTC**, el bot entra en modo de liquidación forzada semanal, cerrando todas las posiciones abiertas a precio de mercado y poniéndose en pausa de descanso de fin de semana para evitar huecos de mercado (gaps) y baja liquidez durante el fin de semana.

---

_Nota: Para reiniciar o depurar el bot individualmente con logs extendidos por consola, utiliza la bandera `-d` o `--debug` en la terminal al ejecutar `.venv/bin/python3 main.py`. Siempre usar el `.venv` para ejecutar e instalar dependencias, nunca instalar paquetes globalmente en el sistema operativo._
