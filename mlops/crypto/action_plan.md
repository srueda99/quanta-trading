# Plan de Acción: Evolución del Quant CryptoBot

Tras ejecutar 13 iteraciones exhaustivas sobre datos tabulares estáticos (indicadores técnicos tradicionales como RSI, ADX, RVOL) utilizando una variedad de algoritmos (XGBoost, Random Forest, Logistic Regression, SVM, MLP), hemos llegado a una conclusión estadísticamente sólida: **El conjunto de características actual no contiene suficiente señal (Alpha) direccional aislada para superar el ruido inherente del mercado de criptomonedas (Log Loss constante en ~0.69).**

El mercado ha internalizado los indicadores tradicionales. Para obtener una ventaja estadística, debemos evolucionar nuestro enfoque hacia datos de microestructura, análisis de series temporales complejas y contexto externo.

Este plan de acción detalla los pasos a seguir para las próximas fases del proyecto.

---

## FASE 1: Evolución del Data Miner (Buscando el *Alpha* Real)

La prioridad principal es enriquecer el conjunto de datos con información que no esté directamente derivada del precio y que refleje la intención institucional y el sentimiento del mercado.

### 1.1 Datos de Microestructura del Mercado (Orderbook & Trades)
Los algoritmos de alta frecuencia operan con el libro de órdenes, no con el RSI. Debemos capturar el desequilibrio entre compradores y vendedores.

**Nuevas Variables a Extraer:**
*   **Orderbook Imbalance (OIR):** Ratio entre el volumen de *Bids* (compras) y *Asks* (ventas) en los primeros N niveles de profundidad. Un OIR alto a menudo precede una subida de precios.
*   **Volumen de Compras vs. Ventas a Mercado (Taker Buy/Sell Volume):** ¿Quién está siendo agresivo tomando liquidez del libro?
*   **Delta de Volumen Acumulado (CVD):** La suma continua de (Taker Buy Volume - Taker Sell Volume). Las divergencias entre el precio y el CVD son señales poderosas.
*   **Datos de Liquidaciones:** Volumen de posiciones Long/Short liquidadas. Los *squeezes* suelen marcar el agotamiento de un movimiento.
*   **Open Interest (OI) y Funding Rates (Más granulares):** Cambios rápidos en OI junto con picos en Funding Rates indican apalancamiento direccional excesivo.
*   **Profundidad del Mercado (Market Depth):** Liquidez total disponible un % por encima y por debajo del precio actual.

### 1.2 Análisis de Sentimiento y Flujo de Noticias (Contexto Externo)
El mercado cripto es altamente susceptible a la narrativa y al pánico/euforia.

**Nuevas Variables a Extraer:**
*   **Índice Fear & Greed:** Capturar el estado de ánimo general del mercado cripto.
*   **Sentimiento en Twitter/X (NLP):** Minar tweets de cuentas clave (ej. WhaleAlerts, analistas top, noticias macro) y pasar los textos por un modelo como VADER o RoBERTa para clasificar el sentimiento en la ventana de tiempo actual.
*   **Volumen de Búsqueda de Google Trends:** Interés *retail* (búsquedas de "comprar bitcoin", "crypto crash").
*   **Métricas On-Chain Básicas:** Flujo de entrada/salida de exchanges (Exchange Inflow/Outflow). Entradas masivas de BTC/USDT pueden indicar intención de venta/compra respectivamente.

---

## FASE 2: Evolución de la Variable Objetivo (Target Engineering)

Intentar predecir un "SHORT/LONG" determinista en la siguiente vela a menudo es tratar de predecir ruido aleatorio intradía. Debemos reevaluar qué le pedimos al modelo.

### 2.1 Reestructuración del *Target*
*   **Predicción de Volatilidad (Rompimiento vs. Rango):** En lugar de direccionalidad, predecir si la próxima ventana tendrá un rango verdadero (True Range) mayor al X%. Es más fácil predecir que *algo va a pasar* a predecir *hacia dónde*. Si el bot sabe que viene volatilidad, puede usar estrategias de opciones (straddles) o *grid trading* dinámico.
*   **Clasificación Tri-Clase con Umbrales Estrictos:** Actualmente forzamos al modelo a decidir 1 o -1. Deberíamos definir clases como: Fuerte Subida (1), Fuerte Bajada (-1), y **Rango/Ruido (0)** (cuando el retorno futuro es menor a las comisiones del exchange). Entrenar al modelo para predecir "No Operar" es vital.
*   **Predicción Basada en Eventos (Triple-Barrier Method):** Inspirado en Marcos López de Prado. En lugar de predecir tras N minutos, definir una barrera superior (Take Profit), una barrera inferior (Stop Loss) y una barrera temporal (Time-out). La variable objetivo es qué barrera se tocó primero. Esto se alinea perfectamente con la ejecución de trading real.

---

## FASE 3: Evolución de la Arquitectura de Machine Learning (Modelado Espacial y Temporal)

Los modelos tabulares fallan al no comprender la secuencia temporal de los eventos. Un RSI de 70 tiene un significado distinto si viene de 30 (impulso fuerte) o si lleva 10 velas rondando 70 (tendencia prolongada).

### 3.1 Modelos Secuenciales (Time-Series Deep Learning)
Debemos pasar de features "aplanados" (datos estáticos por fila) a secuencias tridimensionales `(número_de_muestras, ventana_de_tiempo, número_de_features)`.

*   **Redes Neuronales Recurrentes (LSTM / GRU):** Especialistas en aprender dependencias a corto y largo plazo. Pueden recordar qué pasó hace 10 periodos y relacionarlo con el *Orderbook Imbalance* actual.
*   **Temporal Convolutional Networks (TCN):** Usan convoluciones causales unidimensionales. Suelen entrenar más rápido que las LSTM y capturar relaciones locales (ej. micro-patrones en el CVD) de forma más eficiente.
*   **Transformers para Series Temporales (Time-Series Transformers):** Modelos basados en el mecanismo de atención. Pueden identificar qué eventos históricos específicos (en la ventana de datos) tienen mayor relevancia predictiva para el precio futuro, ignorando el ruido temporal irrelevante.

### 3.2 Enfoques Alternativos y Entornos de Ejecución
*   **Autoencoders para Detección de Anomalías:** Entrenar un Autoencoder solo con periodos de mercado "normal" o lateral. Cuando el Autoencoder falla en reconstruir los datos de entrada (alto error de reconstrucción), significa que ha entrado un régimen anómalo (posible *breakout* inminente), lo que sirve como señal temprana para el bot.
*   **Reinforcement Learning (RL):** Abandonar la clasificación supervisada pura y construir un entorno donde un agente (DQN, PPO) sea recompensado por la ganancia (PnL) y penalizado por el *drawdown*. El agente aprende no solo a predecir la dirección, sino a gestionar el tamaño de la posición y el riesgo en función de la incertidumbre.

---

## Hoja de Ruta Ejecutiva

1.  **Semana 1:** Actualizar `data_miner.py` para conectar a websockets de Bybit (Level 2 Orderbook, Trades, Liquidations) y persistir esta microestructura en PostgreSQL.
2.  **Semana 2:** Implementar el "Triple-Barrier Method" para crear la nueva variable objetivo y refactorizar el código de carga de datos para generar ventanas de tiempo (arrays 3D).
3.  **Semana 3:** Desarrollar el pipeline inicial en TensorFlow/PyTorch utilizando una red LSTM o TCN para la primera prueba de concepto secuencial.
4.  **Semana 4 (Backlog):** Investigar e integrar APIs para extracción de sentimiento de Twitter/News y métricas macroeconómicas de baja frecuencia como capa final de contexto para el modelo.