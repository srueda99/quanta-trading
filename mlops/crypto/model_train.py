import os
import json
import joblib
import numpy as np
import pandas as pd
import seaborn as sns
import matplotlib.pyplot as plt
from sqlalchemy import create_engine, text
from xgboost import XGBClassifier
from sklearn.model_selection import TimeSeriesSplit, RandomizedSearchCV
from sklearn.utils.class_weight import compute_sample_weight
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    classification_report,
    confusion_matrix,
    accuracy_score,
    f1_score,
    log_loss,
    brier_score_loss
)

# 0. CARGA DE DATOS
# Cargar datos desde la DB
print("📥  Conectando a Postgres y cargando Dataset...")
with open('config.json', 'r') as f:
    config = json.load(f)
db = config.get('database', {})
db_url = f"postgresql://{db.get('user', 'postgres')}:{db.get('password', 'postgres')}@{db.get('host', 'localhost')}:{db.get('port', 5432)}"
engine = create_engine(db_url)
# Usa un query para obtener todas las métricas
query = "SELECT * FROM market_metrics ORDER BY timestamp ASC;"
df = pd.read_sql(query, engine)
print(f"✅  Datos cargados con éxito. Forma original: {df.shape}")
print("\n👉  INFO DE LOS DATOS:")
df.info()

# 1. CALIDAD DE DATOS
# Asegura que la variable 'result' sea estrictamente binaria (-1 o 1).
df = df[df['result'] != 0].copy()
df = df.dropna(subset=['result']).copy()
# Mapeo a Binario para matemática de XGBoost
MAP_BINARIO = {-1: 0, 1: 1, 'SHORT': 0, 'LONG': 1}
LABEL_MAP_INV = {0: -1, 1: 1}
df['result'] = df['result'].map(MAP_BINARIO).astype(int)
df['bot_direction'] = df['bot_direction'].map(MAP_BINARIO)
df['bot_direction'] = df['bot_direction'].ffill().fillna(0).astype(int)
# Convertir categóricas nativas
df['day_week'] = df['day_week'].astype('category')
df['regime_detected'] = df['regime_detected'].astype('category')
# df['bot_direction'] = df['bot_direction'].astype('category')
# df['result'] = df['result'].astype('category')
# Descarta las columnas de control y metadatos para evitar Data Leakage
df = df.drop(columns=['snapshot_id', 'symbol', 'close_price', 'open_interest', 'forward_return_pct'], errors='ignore')
# Elimina duplicados
if df.duplicated().sum() > 0:
    print(f"Eliminando {df.duplicated().sum()} registros duplicados...")
    df = df.drop_duplicates()
# Imputa los datos nulos
print(f"Verificando datos nulos...")
columns_to_impute = [
    'rsi','rvol','adx','atr','atr_avg','ema_slope', 'macro_dist_pct',
    'funding_rate', 'rsi_lag_1', 'rsi_lag_2', 'rsi_lag_3', 'rsi_velocity',
    'rvol_lag_1', 'rvol_lag_2', 'rvol_lag_3', 'rvol_velocity',
    'adx_lag_1', 'adx_lag_2', 'adx_lag_3', 'adx_velocity',
    'ema_slope_lag_1', 'ema_slope_lag_2', 'ema_slope_lag_3', 'ema_slope_velocity',
    'market_score'
]
if df[columns_to_impute].isnull().sum().sum() > 0:
    imp_media = SimpleImputer(missing_values=np.nan, strategy='median')
    df[columns_to_impute] = imp_media.fit_transform(df[columns_to_impute])

# 2. PREPROCESAMIENTO
# Transformación Seno/Coseno de la hora del día
df['timestamp'] = pd.to_datetime(df['timestamp'])
df['hour_sin'] = np.sin(2 * np.pi * df['timestamp'].dt.hour / 24)
df['hour_cos'] = np.cos(2 * np.pi * df['timestamp'].dt.hour / 24)
# Transformación Seno/Coseno del mes del año
df['month_sin'] = np.sin(2 * np.pi * df['timestamp'].dt.month / 12)
df['month_cos'] = np.cos(2 * np.pi * df['timestamp'].dt.month / 12)
df = df.drop(columns='timestamp', errors='ignore')
# Análisis de correlaciones
df_dummy = pd.get_dummies(df, columns=['day_week', 'regime_detected'], drop_first=False)
correlations = df_dummy.corrwith(df_dummy['result'])
print("\n👉  MATRIZ DE CORRELACIONES:")
print(correlations.sort_values(ascending=False).to_string())

# 3. CONFIGURACIÓN DEL MODELO
X = df.drop(columns='result', errors='ignore').copy()
y = df['result'].values
# Muestra la distribución de clases
print("\n👉  DISTRIBUCIÓN DE CLASES EN BASE DE DATOS:")
for label, count in zip(*np.unique(y, return_counts=True)):
    pct = count / len(y) * 100
    name = LABEL_MAP_INV[label]
    print(f"  Clase {name:+d} → {count:,} ({pct:.1f}%)")
# 80% train, 20% test
split_idx = int(len(X) * 0.80)
X_train, X_test = X.iloc[:split_idx], X.iloc[split_idx:]
y_train, y_test = y[:split_idx], y[split_idx:]
print(f"\nTrain: {len(X_train):,} filas | Test: {len(X_test):,} filas")
# Balanceo de pesos para compensar penalizaciones analíticas
sample_weights = compute_sample_weight(class_weight='balanced', y=y_train)

# 4. HIPERPARAMETRIZACIÓN AUTOMATIZADA
print("\n🔎  INICIANDO BÚSQUEDA AUTOMATIZADA DE HIPERPARÁMETROS...")
# Validación cruzada temporal de 3 iteraciones
tscv = TimeSeriesSplit(n_splits=3)
param_dist = {
    'max_depth': [3, 4, 5, 6, 7, 8],             # Profundidades de árbol
    'learning_rate': [0.01, 0.02, 0.05, 0.1],    # Velocidad de convergencia del gradiente
    'n_estimators': [200, 300, 400, 500],        # Cantidad máxima de árboles a construir por iteración
    'subsample': [0.6, 0.7, 0.8, 0.9],           # Porcentaje de filas a usar en cada sub-árbol
    'colsample_bytree': [0.6, 0.7, 0.8, 0.9],    # Porcentaje de features a evaluar por corte
    'reg_alpha': [0, 0.01, 0.1, 1.0],            # Regularización L1
    'reg_lambda': [1.0, 5.0, 10.0, 20.0]         # Regularización L2
}
# Modelo base
base_model = XGBClassifier(
    objective='binary:logistic',
    tree_method='hist',
    random_state=42,
    n_jobs=-1,
    enable_categorical=True,
    eval_metric='logloss'
)
# Se prueba el modelo con varias combinaciones de hiperparámetros
random_search = RandomizedSearchCV(
    estimator=base_model,
    param_distributions=param_dist,
    n_iter=50,
    scoring='f1',
    cv=tscv,
    random_state=42,
    n_jobs=-1,
    verbose=1
)
random_search.fit(X_train, y_train, sample_weight=sample_weights)
print(f"\n🏆  MEJORES HIPERPARÁMETROS ENCONTRADOS:\n{json.dumps(random_search.best_params_, indent=4)}")
# Se selecciona la mejor configuración de parámetros
best_model = random_search.best_estimator_

# 5. ENTRENAMIENTO
print("\n🧠  Ejecutando entrenamiento final...")
best_model.set_params(early_stopping_rounds=30)
best_model.fit(
    X_train, y_train,
    sample_weight=sample_weights,
    eval_set=[(X_test, y_test)],
    verbose=False
)
print("✅  Entrenamiento completado.")

# 6.1 EVALUACIÓN CATEGÓRICA (UMBRAL DURO 0.5)
y_pred_hard = best_model.predict(X_test)
y_pred_labels = [LABEL_MAP_INV[p] for p in y_pred_hard]
y_test_labels = [LABEL_MAP_INV[p] for p in y_test]
print("\n📝  REPORTE DE CLASIFICACIÓN")
print(classification_report(y_test_labels, y_pred_labels, labels=[-1, 1], target_names=['SHORT(-1)', 'LONG(1)']))
# Matriz de Confusión
cm = confusion_matrix(y_test_labels, y_pred_labels, labels=[-1, 1])
plt.figure(figsize=(6, 4))
sns.heatmap(cm, annot=True, fmt='d', cmap='Blues',
            xticklabels=['SHORT', 'LONG'],
            yticklabels=['SHORT', 'LONG'])
plt.title('Matriz de Confusión — Quanta Oracle')
plt.ylabel('Realidad del Mercado')
plt.xlabel('Predicción del Modelo')
plt.tight_layout()
plt.savefig('confusion_matrix.png', dpi=150)
plt.close()

# 6.2 EVALUACIÓN PROBABILÍSTICA
y_pred_proba = best_model.predict_proba(X_test)[:, 1]
loss = log_loss(y_test, y_pred_proba)
brier = brier_score_loss(y_test, y_pred_proba)
print("\n📈  EVALUACIÓN DE CERTEZA (CALIBRACIÓN DE PROBABILIDADES):")
print(f"  Log Loss:    {loss:.4f} (Ideal: 0.0. Azar: 0.69)")
print(f"  Brier Score: {brier:.4f} (Ideal: 0.0. Azar: 0.25)")
# Reporte de poder predictivo por indicador
feat_importance = pd.Series(best_model.feature_importances_, index=X.columns.tolist())
print("\n🎯  IMPORTANCIA DE FEATURES")
print(feat_importance.sort_values(ascending=False).to_string())

# 7. EXPORTACIÓN DEL ARTIFACTO DE PRODUCCIÓN
print("\n📦  Empaquetando y guardando entorno del modelo...")
joblib.dump(best_model, 'quanta_model.pkl')
if 'imp_media' in locals():
    joblib.dump(imp_media, 'quanta_imputer.pkl')
joblib.dump(X.columns.tolist(), 'quanta_features.pkl')
print("✅  [MLOPS] Artefactos guardados exitosamente.")