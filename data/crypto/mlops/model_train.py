import os
import gc
import json
import joblib
import numpy as np
import pandas as pd
import seaborn as sns
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sqlalchemy import create_engine
from xgboost import XGBClassifier
from sklearn.model_selection import TimeSeriesSplit, RandomizedSearchCV
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    classification_report,
    confusion_matrix,
    log_loss,
    roc_auc_score,
)

SNAPSHOT_ID = 'QUANTA_V5'
# Forward Candles (24h)
HORIZON_CANDLES = 96
# Tamaño de las velas
CANDLE_MINUTES = 15
# Iteraciones de busqueda de hiperparametros
SEARCH_ITERS = int(os.environ.get('QUANTA_SEARCH_ITERS', 15))
# Máximo de filas para busqueda
SEARCH_MAX_ROWS = int(os.environ.get('QUANTA_SEARCH_MAX_ROWS', 250_000))
# Costos operativos (comisión ida y vuelta + slippage estimado)
FEE_RT_PCT = 0.12
# Mínimo de operaciones
MIN_TRADES = 150
# Precisión máxima para sospechar de fuga
LEAKAGE_PRECISION = 0.58
# Cobertura máxima para sospechar de fuga
LEAKAGE_COVERAGE = 0.30

# =====================
# CARGA DE DATOS
# =====================
print("🗄️  Conectando a Postgres...")
with open('config.json', 'r') as f:
    config = json.load(f)
db = config.get('database', {})
db_url = f"postgresql://{db.get('user', 'postgres')}:{db.get('password', 'postgres')}@{db.get('host', 'localhost')}:{db.get('port', 5432)}"
engine = create_engine(db_url)
query = f"SELECT * FROM ml_features WHERE snapshot_id = '{SNAPSHOT_ID}' ORDER BY timestamp ASC;"
# Carga los datos en un dataframe
df = pd.read_sql(query, engine)
float_cols = df.select_dtypes(include='float64').columns
df[float_cols] = df[float_cols].astype(np.float32)
print(f"✅  Datos cargados con éxito.")

# =====================
# CALIDAD DE DATOS
# =====================
df = df.dropna(subset=['result']).copy()
df['result'] = df['result'].astype(int)
df['timestamp'] = pd.to_datetime(df['timestamp'], utc=True)
# Conversión a tipos categóricos
df['day_week'] = df['day_week'].astype('category')
df['symbol'] = df['symbol'].astype('category')
# Elimina duplicados exactos
dups = df.duplicated(subset=['symbol', 'timestamp']).sum()
if dups > 0:
    print(f"Eliminando {dups} registros duplicados...")
    df = df.drop_duplicates(subset=['symbol', 'timestamp'])

# =====================
# PREPROCESAMIENTO
# =====================
# Aplica las funciones de Seno/Coseno a la hora
df['hour_sin'] = np.sin(2 * np.pi * df['hour'] / 24)
df['hour_cos'] = np.cos(2 * np.pi * df['hour'] / 24)
# Calcula los rankings cross-seccionales
for col in ['ret_24', 'ret_96', 'ret_288', 'rel_str_96', 'oi_chg_24', 'funding_z']:
    df[f'xs_rank_{col}'] = df.groupby('timestamp', observed=True)[col].rank(pct=True).astype(np.float32)
# Excluye columnas de metadatos
META_COLS = ['snapshot_id', 'close_price', 'forward_return_pct', 'result', 'hour']
FEATURE_COLS = [c for c in df.columns if c not in META_COLS + ['timestamp']]
NUMERIC_COLS = [c for c in FEATURE_COLS if c not in ('day_week', 'symbol')]
# Muestra la distribución de clases
print("\n👉  DISTRIBUCIÓN DE CLASES:")
for label, count in df['result'].value_counts().sort_index().items():
    print(f"   Clase {label:+d} 👉 {count:,} ({count / len(df) * 100:.1f}%)")
# Limpieza de datos
split_ts = df['timestamp'].quantile(0.80)
purge_delta = pd.Timedelta(minutes=HORIZON_CANDLES * CANDLE_MINUTES)
train_mask = df['timestamp'] <= (split_ts - purge_delta)
test_mask = df['timestamp'] > split_ts
df_train, df_test = df[train_mask].copy(), df[test_mask].copy()
print(f"\nTrain: {len(df_train):,} filas (hasta {df_train['timestamp'].max()})")
print(f"Test:  {len(df_test):,} filas (desde {df_test['timestamp'].min()})")
# Imputación de nulos con la mediana
imp_media = SimpleImputer(missing_values=np.nan, strategy='median')
df_train[NUMERIC_COLS] = imp_media.fit_transform(df_train[NUMERIC_COLS])
df_test[NUMERIC_COLS] = imp_media.transform(df_test[NUMERIC_COLS])
# Se limpian los resultados neutros
df_fit_all = df_train[df_train['result'] != 0]
X_train = df_fit_all[FEATURE_COLS].copy()
# Se etiqueta el resultado como 1 si es LONG y 0 si es SHORT
y_train = (df_fit_all['result'] == 1).astype(int).values
X_test = df_test[FEATURE_COLS].copy()
y_test_result = df_test['result'].values
fwd_ret_test = np.asarray(df_test['forward_return_pct'].values, dtype=np.float64).copy()
# Se conservan símbolo y timestamp del test para reconstruir operaciones
# independientes (una posición por símbolo a la vez) en el barrido de τ.
symbol_test = df_test['symbol'].astype(str).values
ts_test = df_test['timestamp'].values.astype('datetime64[ns]')
D_days = float((ts_test.max() - ts_test.min()) / np.timedelta64(1, 'D'))
print(f"Train filtrado: {len(X_train):,} filas | LONG: {y_train.mean():.1%}")
# Libera los DataFrames intermedios
del df, df_train, df_test, df_fit_all
gc.collect()

# ==================================
# HIPERPARAMETRIZACIÓN AUTOMATIZADA
# ==================================
print(f"\n🔎  INICIANDO BÚSQUEDA DE HIPERPARÁMETROS ({SEARCH_ITERS} iteraciones)...")
search_slice = slice(max(0, len(X_train) - SEARCH_MAX_ROWS), len(X_train))
X_search, y_search = X_train.iloc[search_slice], y_train[search_slice]
tscv = TimeSeriesSplit(n_splits=3, gap=HORIZON_CANDLES)
# Hiperparámetros posibles
param_dist = {
    'max_depth': [3, 4, 5, 6, 8],
    'learning_rate': [0.02, 0.05, 0.1],
    'n_estimators': [200, 400],
    'min_child_weight': [1, 10, 50, 200],
    'subsample': [0.7, 0.8, 0.9],
    'colsample_bytree': [0.6, 0.8],
    'reg_alpha': [0, 0.1, 1.0],
    'reg_lambda': [1.0, 5.0, 20.0],
}
base_model = XGBClassifier(
    objective='binary:logistic',
    tree_method='hist',
    random_state=42,
    n_jobs=-1,
    enable_categorical=True,
    eval_metric='logloss',
)
random_search = RandomizedSearchCV(
    estimator=base_model,
    param_distributions=param_dist,
    n_iter=SEARCH_ITERS,
    scoring='roc_auc',
    cv=tscv,
    random_state=42,
    n_jobs=1,
    verbose=1,
)
random_search.fit(X_search, y_search)
print(f"\n🏆  MEJORES HIPERPARÁMETROS ENCONTRADOS:\n{json.dumps(random_search.best_params_, indent=4)}")
print(f"    ROC-AUC (CV temporal purgada): {random_search.best_score_:.4f}")

# ==========================
# ENTRENAMIENTO FINAL
# ==========================
print("\n🧠  Ejecutando entrenamiento final...")
val_split = int(len(X_train) * 0.90)
X_fit, X_val = X_train.iloc[:val_split - HORIZON_CANDLES], X_train.iloc[val_split:]
y_fit, y_val = y_train[:val_split - HORIZON_CANDLES], y_train[val_split:]
# Configuración del modelo
best_model = XGBClassifier(
    objective='binary:logistic',
    tree_method='hist',
    random_state=42,
    n_jobs=-1,
    enable_categorical=True,
    eval_metric='logloss',
    early_stopping_rounds=50,
    **random_search.best_params_,
)
best_model.fit(X_fit, y_fit, eval_set=[(X_val, y_val)], verbose=False)
print(f"✅  Entrenamiento completado ({best_model.best_iteration + 1} árboles).")

# ==========================
# EVALUACIÓN GLOBAL
# ==========================
# Predice la probabilidad de LONG en el conjunto de prueba
p_long = best_model.predict_proba(X_test)[:, 1]
# Filtra las velas resueltas
resolved = y_test_result != 0
# Convierte el resultado a binario
y_test_bin = (y_test_result[resolved] == 1).astype(int)
# Calcula métricas de decisión
auc = roc_auc_score(y_test_bin, p_long[resolved])
# Califica la seguridad de las predicciones
loss = log_loss(y_test_bin, p_long[resolved])
# Tasa real de aciertos
base_rate = y_test_bin.mean()
chance_loss = log_loss(y_test_bin, np.full_like(p_long[resolved], base_rate))
print("\n📈  EVALUACIÓN DE CERTEZA (VELAS RESUELTAS DEL TEST):")
print(f"  ROC-AUC:  {auc:.4f} (Azar: 0.50)")
print(f"  Log Loss: {loss:.4f} (Azar con base rate {base_rate:.1%}: {chance_loss:.4f})")
# Reporte de referencia con umbral 0.5
y_pred_05 = np.where(p_long[resolved] >= 0.5, 1, -1)
y_true_dir = y_test_result[resolved]
print("\n📝  REPORTE DE CLASIFICACIÓN (UMBRAL 0.5)")
print(classification_report(y_true_dir, y_pred_05, labels=[-1, 1], target_names=['SHORT(-1)', 'LONG(1)'], zero_division=0))
cm = confusion_matrix(y_true_dir, y_pred_05, labels=[-1, 1])
plt.figure(figsize=(6, 4))
sns.heatmap(cm, annot=True, fmt='d', cmap='Blues',
            xticklabels=['SHORT', 'LONG'], yticklabels=['SHORT', 'LONG'])
plt.title('Matriz de Confusión')
plt.ylabel('Realidad del Mercado')
plt.xlabel('Predicción del Modelo')
plt.tight_layout()
plt.savefig('confusion_matrix.png', dpi=150)
plt.close()

# ================================
# EVALUACIÓN CON UMBRAL OPTIMIZADO
# ================================
side = np.where(p_long >= 0.5, 1, -1)
p_side = np.maximum(p_long, 1 - p_long)
n_test = len(p_long)
# Asume que una operación permanece abierta por el horizonte completo (24h)
HOLD_TD = np.timedelta64(HORIZON_CANDLES * CANDLE_MINUTES, 'm')
# FUNCTION - Filtra señales solapadas: una posición por símbolo a la vez
def independent_trade_mask(emit):
    taken = np.zeros(n_test, dtype=bool)
    last_free = {}
    for i in np.flatnonzero(emit):
        s = symbol_test[i]
        t = ts_test[i]
        if s not in last_free or t >= last_free[s]:
            taken[i] = True
            last_free[s] = t + HOLD_TD
    return taken
# Reporte de benchmark con umbrales deslizantes
print("\n📝  REPORTE CON DIFERENTES UMBRALES DE CONVICCIÓN (τ):")
print(f"{'UMBRAL':>6} {'SEÑALES':>9} {'COBERTURA':>10} {'PRECISION':>10} {'OPS/DÍA':>9} {'NETO/SEÑ%':>10} {'NET_TOTAL%':>10}")
sweep_results = []
# Se itera sobre un umbral que va desde 0.5 hasta 0.7 con incrementos de 0.01
for tau in np.arange(0.50, 0.71, 0.01):
    # Se emiten señales cuando la probabilidad es mayor o igual al umbral
    emit = p_side >= tau
    n_sig = int(emit.sum())
    if n_sig == 0:
        continue
    # Se filtran las velas resueltas que hayan superado el umbral
    em_res = emit & resolved
    # Se determina si la señal fue correcta
    wins = (y_test_result[em_res] == side[em_res])
    # Máscaras para filtrar por dirección
    long_mask = em_res & (side == 1)
    short_mask = em_res & (side == -1)
    # Precisión por dirección
    prec_long = (y_test_result[long_mask] == 1).mean() if long_mask.sum() else np.nan
    prec_short = (y_test_result[short_mask] == -1).mean() if short_mask.sum() else np.nan
    # Precisión total
    prec_total = float(wins.mean()) if em_res.sum() else np.nan
    # Retorno bruto por señal
    gross = float(np.mean(side[emit] * fwd_ret_test[emit]))
    # Retorno neto por señal
    net = gross - FEE_RT_PCT
    # Operaciones ejecutables
    taken = independent_trade_mask(emit)
    n_trades = int(taken.sum())
    net_trades = float(np.mean(side[taken] * fwd_ret_test[taken]) - FEE_RT_PCT) if n_trades else None
    trades_per_day = n_trades / D_days
    total_net = n_trades * net_trades if n_trades else None
    sweep_results.append({'tau': round(float(tau), 2), 'signals': n_sig,
                          'coverage': n_sig / n_test, 'precision': prec_total,
                          'precision_long': None if np.isnan(prec_long) else float(prec_long),
                          'precision_short': None if np.isnan(prec_short) else float(prec_short),
                          'avg_gross_ret_pct': gross, 'avg_net_ret_pct': net,
                          'n_trades': n_trades, 'trades_per_day': trades_per_day,
                          'net_ret_per_trade_pct': net_trades,
                          'total_net_ret_pct': total_net})
    tn_str = f"{total_net:>10.2f}" if total_net is not None else f"{'—':>10}"
    print(f"{tau:>6.2f} {n_sig:>9,} {n_sig / n_test:>9.1%} {prec_total:>10.1%} {trades_per_day:>9.1f} {net:>10.4f} {tn_str}")

# ================================
# SELECCIÓN DEL PUNTO DE OPERACIÓN
# ================================
# FUNCTION - Se elige el τ que maximice la rentabilidad neta
def select_operating_point(rows):
    def eligible(r):
        if r['n_trades'] < MIN_TRADES:
            return False
        if r['net_ret_per_trade_pct'] is None or r['net_ret_per_trade_pct'] <= 0:
            return False
        if (r['precision'] is not None and r['precision'] > LEAKAGE_PRECISION
                and r['coverage'] > LEAKAGE_COVERAGE):
            return False
        return True
    cands = [r for r in rows if eligible(r)]
    if not cands:
        return None
    return max(cands, key=lambda r: r['total_net_ret_pct'])
# Veredicto del τ óptimo
operating = select_operating_point(sweep_results)
print("\n⭐️⭐️⭐️  PUNTO DE OPERACIÓN SELECCIONADO:")
if operating:
    leak = (operating['precision'] is not None and operating['precision'] > LEAKAGE_PRECISION
            and operating['coverage'] > LEAKAGE_COVERAGE)
    print(f"⭐️  τ = {operating['tau']}")
    print(f"⭐️  Precisión Direccional  = {operating['precision']:.1%}")
    print(f"⭐️  Operaciones/Día        = {operating['trades_per_day']:.1f} ({operating['n_trades']:,} en {D_days:.0f} días)")
    print(f"⭐️  Neto por operación     = {operating['net_ret_per_trade_pct']:.4f}%")
    print(f"⭐️  Neto agregado (test)   = {operating['total_net_ret_pct']:.2f}%")
    print(f"🔥  Retorno Mensual Proyectado = {(operating['total_net_ret_pct'] / D_days) * 30:.2f}%")
    print(f"{'⚠️  REVISAR FUGA (precisión alta con cobertura amplia)' if leak else '✅  Sin firma de fuga de datos'}")
else:
    print(f"❌  Ningún τ superó los filtros (≥{MIN_TRADES} ops, neto>0, sin fuga).")
# Reporte de poder predictivo por indicador
feat_importance = pd.Series(best_model.feature_importances_, index=FEATURE_COLS)
print("\n🎯  IMPORTANCIA DE FEATURES (TOP 25)")
print(feat_importance.sort_values(ascending=False).head(25).to_string())

# =============================
# EXPORTACIÓN DE LOS ARTEFACTOS
# =============================
print("\n📦  Empaquetando y guardando entorno del modelo...")
joblib.dump(best_model, 'quanta_model.pkl')
joblib.dump(imp_media, 'quanta_imputer.pkl')
joblib.dump(FEATURE_COLS, 'quanta_features.pkl')
metadata = {
    'snapshot_id': SNAPSHOT_ID,
    'model_type': 'binary_conditional_direction',
    'horizon_candles': HORIZON_CANDLES,
    'signal_rule': 'LONG si p_long >= tau; SHORT si p_long <= 1 - tau; NEUTRO en otro caso',
    'selection_objective': 'max_total_net_return_over_independent_trades',
    'test_period_days': D_days,
    'operating_threshold': operating['tau'] if operating else None,
    'operating_precision': operating['precision'] if operating else None,
    'operating_coverage': operating['coverage'] if operating else None,
    'operating_trades_per_day': operating['trades_per_day'] if operating else None,
    'operating_net_ret_per_trade_pct': operating['net_ret_per_trade_pct'] if operating else None,
    'operating_total_net_ret_pct': operating['total_net_ret_pct'] if operating else None,
    'test_auc': float(auc),
    'test_log_loss': float(loss),
    'threshold_sweep': sweep_results,
}
with open('quanta_metadata.json', 'w') as f:
    json.dump(metadata, f, indent=2)
print("✅  [MLOPS] Artefactos guardados exitosamente (modelo, imputer, features, metadata).")
