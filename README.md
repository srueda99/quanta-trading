# QUANTATRADING BOT

## OVERVIEW

Este Bot se despliega usando Docker Compose, las imágenes deben ser creadas anteriormente usando los Dockerfiles de cada carpeta. Para hacer un despliegue completo a AWS se puede usar el archivo `deploy.yaml` en GitHub Actions y agregar los repectivos secretos.

## ESTRUCTURA DE CARPETAS

```
src/
├── Crypto/                 # Módulo de trading de criptomonedas
│   ├── main.py             # Orquestador principal (Bucle principal)
│   ├── account.py          # Establece la conexión al exchange
│   ├── monitor.py          # Obtiene todos los datos de los activos y el mercado
│   ├── config.json         # Parámetros de configuración
│   ├── Dockerfile          # Dockerfile para la creación de la imagen
│   ├── .dockerignore
│   ├── requirements.txt    # Dependencias de Python
│   ├── core/
│   │   ├── market_analyzer.py  # Analiza el mercado y decide la estrategia a tomar
│   │   ├── state_manager.py    # Gestor de estado (posiciones, historial)
│   │   ├── risk_manager.py     # Gestión de riesgos (posicionamiento, SL)
│   │   ├── circuit_breaker.py  # Para las operaciones luego de varias pérdidas
│   │   └── notifier.py         # Notificaciones por Telegram
│   └── strategies/
│       ├── momentum_breakout.py      # Estrategia de rupturas de momentum
│       ├── bollinger_reversion.py    # Estrategia de reversión a la media con Bandas de Bollinger
│       └── base_strategy.py          # Clase abstracta para las estrategias
│
├── Stocks/                 # Módulo de trading de acciones
│   ├── main.py             # Orquestador principal (Bucle principal)
│   ├── account.py          # Establece la conexión al exchange
│   ├── monitor.py          # Obtiene todos los datos de los activos y el mercado
│   ├── config.json         # Parámetros de configuración
│   ├── Dockerfile          # Dockerfile para la creación de la imagen
│   ├── .dockerignore
│   ├── requirements.txt    # Dependencias de Python
│   ├── core/
│   │   ├── market_analyzer.py  # Analiza el mercado y decide la estrategia a tomar
│   │   ├── state_manager.py    # Gestor de estado (posiciones, historial)
│   │   ├── risk_manager.py     # Gestión de riesgos (posicionamiento, SL)
│   │   ├── circuit_breaker.py  # Para las operaciones luego de varias pérdidas
│   │   └── notifier.py         # Notificaciones por Telegram
│   └── strategies/
│       ├── momentum_breakout.py      # Estrategia de rupturas de momentum
│       ├── bollinger_reversion.py    # Estrategia de reversión a la media con Bandas de Bollinger
│       └── base_strategy.py          # Clase abstracta para las estrategias
├── aws/
│   └── ...                # Archivos de despliegue en AWS con Terrafrom
├── .github/workflows/
│   └── deploy.yaml        # Flujo de despliegue en una instancia de AWS
├── docker-compose.yaml    # Archivo de configuración de Docker Compose
└── .gitignore
```

## VERSIONES

### Versión 1.X

#### v1.0

- Versión inicial (Contiene bugs).
- Condiciones duras para entrar en una operación, lo que hace que el bot sea muy conservador.
- Despliegue en AWS Con NAT.

#### v1.1

- Se arreglaron varios bugs del código.
- Se implementó un sistema de puntos en Market Analyzer que aumentó el número de operaciones.
- Reducción de costos al eliminar el NAT Gateway de AWS.
- Se guardan los logs en S3.
- Mejora en el CSV para un posterior análisis de datos (MLOps).
- Se separó el CSV de los trades del de los resultados.

#### v1.2

- Se cambió la condición dura de Pullback en Momentum por un sistema de puntos.
- Se agregaron notas para cada nivel de RSI.
- Se buscó incentivar el Momentum Breakout.
- Cambio más estricto en SHORT para Bollinger.
- Verifica la Macrotendencia Económica en SHORT.

#### v1.3

- El bot ahora no opera los fines de semana.
- El Circuit Breaker se active los viernes a las 7PM UTC.
- Se agregó un función Lambda que apaga la instancia de Viernes a Domingo.
- Notificación de Telegram a errores y a cambios del Circuit Breaker.
- Momentum verifica si la vela actual rompió nivel.
- Bonificación por Hammer y Shooting Star en Bollinger.

#### v1.4

- Circuit Breaker se añade al StateManager (Estado persistente).
- Se parametriza la cantidad de horas que el Circuit Breaker bloquea los trades.

#### v1.5

- Se endurece la condición de reversión para Bollinger en LONG.

### Versión 2.X

#### v2.0

- AWS Policy para eliminar logs antiguos en S3.
- Estado manejado por el State Manager con Redis.
- El bot puede ser controlado por comandos desde Telegram.
- Los trades y el análisis de mercado se guardan en una Base de Datos (PostgreSQL y TimescaleDB).

#### v2.1

- Nuevos queries desde Telegram.
- Se limpian los cooldowns desde Telegram.

### Version 3.X (Planificado)

- MLOps (Limpieza de datos y entrenamiento de un modelo de ML).
- OpenClaw corriendo para análisis inteligente de parámetros.
- Integración con CloudWatch para un monitoreo completo del bot.
- TS basado en ATR.

### Posibles Mejoras Futuras

- Sistema de puntos para Bollinger Reversion.
- Estrategia de Exhausting Reversion.
- Cooldown por símbolo, estrategia y dirección.
- Modo Conservador, Medio y Agresivo.
