# MACHINE LEARNING CRYPTOBOT

Este directorio contiene los archivos usados para entrenar y exportar un modelo de Inteligencia Artificial que sea capaz de detectar patrones en el mercado de criptomonedas y generar señales de compra (1), venta (-1) o neutro (0).

## CONFIG.JSON

Contiene la información necesaria para conectar a la base de datos PostgreSQL que corre local en Docker. Además, contiene la configuración para la extracción de datos desde Bybit, la cual incluye los símbolos a monitorear, el timeframe y el parámetro de workers.

## DATA_MINER.PY

Es el script que se encarga de extraer datos desde Bybit y almacenarlos en la base de datos PostgreSQL.

## MODEL_TRAIN.PY

Es el script encargado de hacer el preprocesamiento de los datos extraídos por el data_miner.py y entrenar un modelo de clasificación XGBoost para generar señales de compra, venta o neutro. Este script debe seguir siempre un plan específico:

1. Carga los datos desde la base de datos PostgreSQL.
2. Convierte al tipo de dato adecuado, por ejemplo day_week a categorical.
3. Elimina las columnas que no se usarán en el entrenamiento.
4. Elimina duplicados e imputa las filas con nulos.
5. Realiza transformaciones como senoidales y cosenoidales para features temporales.
6. Configura el modelo XGBoost con hiperparámetros optimizados.
7. Entrena el modelo con el mejor conjunto de hiperparámetros encontrado.
8. Evalúa el modelo con validación cruzada.
9. Muestra las métricas y matriz de confusión por clase.
10. Exporta el modelo en formato Pickle.

# CONSIDERACIONES IMPORTANTES

- Siempre usar el ejecutable de python del entorno virtual del proyecto `.venv`. Nunca instalar paquetes globales ni usar el python del sistema.
- La precision del modelo debe estar entre 51% y 58%. Solo se aceptaran modelos con precision dentro de este rango.
