# DATA — Pipeline de datos e investigación de estrategias

Esta carpeta contiene el **pipeline de datos** (extracción desde Bybit → PostgreSQL) y los
**estudios de viabilidad** de las estrategias que evaluamos para el bot de `src/Crypto`.

> **IMPORTANTE**: el plan estratégico completo, con la evidencia y los criterios de
> aceptación de cada vía, vive en `ACTION_PLAN.md` (raíz del repo). Leerlo antes de tocar
> nada. Este archivo describe la carpeta; aquel decide qué construimos y por qué.

## Cambio de rumbo (julio 2026)

El objetivo de esta carpeta **ya NO es entrenar un modelo direccional** ("¿sube o baja?").
Ese experimento (QUANTA_V5) se **descartó con evidencia**: el walk-forward dio AUC medio
**0.509 ± 0.055** (azar) y retorno neto negativo. Predecir dirección a horizonte diario con
features de OHLCV no funciona. Los artefactos de ese modelo quedan **archivados** en
`crypto/mlops/`, no se despliegan.

El rumbo actual son estrategias **market-neutral** (no dependen de adivinar la dirección
del mercado):

- **Vía A — Cross-sectional**: rankear las 28 monedas y operar long top-k / short bottom-k.
- **Vía C — Funding carry**: cosechar el funding rate delta-neutral (spot + perp).
- **Vía B — Volatilidad**: en pausa, como capa de sizing, no como motor.

## Entorno (OBLIGATORIO)

Siempre usar el Python del entorno virtual **`data/.venv`**. Nunca el Python del sistema ni
paquetes globales. Ejemplo: `../.venv/bin/python backtest.py` desde `data/crypto/`.

## Estructura

```text
data/
├── AGENTS.md                 # Este archivo
├── README.md                 # Guía de uso del pipeline
├── requirements.txt          # Dependencias (instalar en .venv)
├── .venv/                    # Entorno virtual (SIEMPRE usar este Python)
└── crypto/
    ├── config.json           # Símbolos (28), timeframe (15m), credenciales de Postgres
    ├── base_data_miner.py    # Pipeline de datos: Fase 1 (sync crudo) + Fase 2 (features)
    ├── backtest.py           # Estudio de viabilidad cross-sectional (vía A)
    └── mlops/                # ARCHIVADO: modelo direccional descartado
        ├── model_train.py    #   entrenamiento XGBoost direccional (no usar)
        └── walkforward.py    #   validación temporal que lo descartó (metodología reutilizable)
```

## Tablas en PostgreSQL (Docker local, contenedor `mlops-db`)

- **`ohlcv_raw`**: cache crudo por símbolo — OHLCV + `funding_rate` + `open_interest`
  (2 años, 28 símbolos perpetuos lineales). Se sincroniza incremental; nunca re-descargar
  todo. **Solo perpetuos** (`defaultType: 'linear'`); no hay spot (la vía C lo necesitaría).
- **`ml_features`**: dataset con ~55 features por vela + `close_price` (snapshot `QUANTA_V5`,
  ~1.9M filas). Los `backtest.py` y estudios de factores leen de aquí sin re-minar.

## BASE_DATA_MINER.PY

Sigue siendo la infraestructura de datos y **no se toca a la ligera**. Dos fases:

1. **Fase 1** (`sync_raw_data`): sincroniza incrementalmente OHLCV + funding + open interest
   hacia `ohlcv_raw`. Paginación con workarounds deliberados de Bybit (el open interest
   ignora `since` → se pagina con `startTime`/`endTime`; las páginas de velas pueden traer
   999 en vez de 1000 → nunca cortar por `len(page) < limit`). **No simplificar esos bloques.**
2. **Fase 2** (`compute_features`): ~55 features vectorizados por vela. El etiquetado
   triple-barrera (`labeling`) es **legacy del modelo direccional descartado**; los features
   siguen siendo útiles como factores para la vía A.

## BACKTEST.PY (vía A — cross-sectional)

Estudio de factibilidad con factores **deterministas** (sin ML todavía, para no
sobreajustar). En cada rebalanceo rankea las 28 monedas por un factor, opera long top-k /
short bottom-k dollar-neutral, y mide retorno **neto de comisiones** por el turnover real.
Reporta IC por factor, retorno anual/mensual, Sharpe y drawdown, con estabilidad por año.
Sin look-ahead: el factor en `t` usa solo información hasta `t`.

## Principios de trabajo (no negociables — ver ACTION_PLAN §1)

1. **Nada se acepta con un solo split.** Todo se valida con walk-forward / múltiples regímenes.
2. **Criterio de aceptación fijado ANTES de correr** (escrito en `ACTION_PLAN.md`).
3. **Determinismo**: semilla fija y `n_jobs=1` en fits que se van a comparar.
4. **Costos siempre incluidos**: comisión ida y vuelta 0.12% + slippage, y el turnover real.
5. **Barato antes que caro**: primero estudios offline sobre la BD; recién después minar
   datos nuevos o escribir servicios.
6. **Papel antes que capital**: 3–4 semanas en modo sombra antes de arriesgar dinero.
7. **Preferir edges estructurales** (carry) sobre edges predictivos (adivinar el futuro).
