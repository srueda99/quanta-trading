"""
WALK-FORWARD — Validación temporal del modelo QUANTA_V5.

NO mejora el modelo ni el AUC: es un INSTRUMENTO DE MEDICIÓN. Responde una sola
pregunta con rigor estadístico: ¿el modelo tiene un edge direccional ESTABLE, o
el "AUC 0.51 rentable" de un split único era ruido de una ventana con suerte?

Cómo: en vez de un solo corte 80/20, entrena y evalúa en muchas ventanas rodantes
a lo largo de los ~2 años (train hasta el mes M → test M+1 → avanza), y reporta la
media ± desviación del AUC out-of-sample y su desglose por régimen. La media sobre
muchos folds es estable aunque cada fit tenga algo de ruido: ESE es el punto.

Mismo modelo, mismos features, mismas protecciones anti-fuga (purga + gap +
imputador solo-train) que base_model_train.py. Hiperparámetros FIJOS y regularizados
(no se hace búsqueda por fold): así se aísla "¿generaliza esta arquitectura en el
tiempo?" del ruido de la búsqueda de hiperparámetros.
"""
import os
import gc
import json
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from sqlalchemy import create_engine
from xgboost import XGBClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import log_loss, roc_auc_score

SNAPSHOT_ID = 'QUANTA_V5'
HORIZON_CANDLES = 96
CANDLE_MINUTES = 15
FEE_RT_PCT = 0.12
# Ventanas del walk-forward (en días)
INITIAL_TRAIN_DAYS = int(os.environ.get('WF_INITIAL_TRAIN_DAYS', 365))
TEST_DAYS = int(os.environ.get('WF_TEST_DAYS', 30))
# Cap de filas de entrenamiento por fold (tail = las más recientes). Acota el
# costo y mantiene folds comparables. Subir si se quiere más fidelidad.
TRAIN_MAX_ROWS = int(os.environ.get('WF_TRAIN_MAX_ROWS', 600_000))
# Mínimos para que un fold sea estadísticamente utilizable
MIN_TRAIN_RESOLVED = 20_000
MIN_TEST_RESOLVED = 500
SEED = 42

# Arquitectura FIJA y regularizada (idéntica en todos los folds)
MODEL_PARAMS = dict(
    objective='binary:logistic',
    tree_method='hist',
    enable_categorical=True,
    eval_metric='logloss',
    n_estimators=300,
    max_depth=4,
    learning_rate=0.05,
    subsample=0.8,
    colsample_bytree=0.8,
    min_child_weight=50,
    reg_alpha=0.1,
    reg_lambda=5.0,
    random_state=SEED,
    n_jobs=int(os.environ.get('WF_NJOBS', -1)),
)

# =====================
# CARGA Y PREPROCESO (una sola vez; idéntico a base_model_train.py)
# =====================
print("🗄️  Conectando a Postgres...")
with open('config.json', 'r') as f:
    config = json.load(f)
db = config.get('database', {})
db_url = f"postgresql://{db.get('user', 'postgres')}:{db.get('password', 'postgres')}@{db.get('host', 'localhost')}:{db.get('port', 5432)}"
engine = create_engine(db_url)
df = pd.read_sql(
    f"SELECT * FROM ml_features WHERE snapshot_id = '{SNAPSHOT_ID}' ORDER BY timestamp ASC;",
    engine,
)
float_cols = df.select_dtypes(include='float64').columns
df[float_cols] = df[float_cols].astype(np.float32)
df = df.dropna(subset=['result']).copy()
df['result'] = df['result'].astype(int)
df['timestamp'] = pd.to_datetime(df['timestamp'], utc=True)
df['day_week'] = df['day_week'].astype('category')
df['symbol'] = df['symbol'].astype('category')
df = df.drop_duplicates(subset=['symbol', 'timestamp'])

# Features derivados (mismos que el trainer). Los xs_rank son cross-seccionales
# (por timestamp): NO filtran información del futuro, se pueden calcular en todo df.
df['hour_sin'] = np.sin(2 * np.pi * df['hour'] / 24)
df['hour_cos'] = np.cos(2 * np.pi * df['hour'] / 24)
for col in ['ret_24', 'ret_96', 'ret_288', 'rel_str_96', 'oi_chg_24', 'funding_z']:
    df[f'xs_rank_{col}'] = df.groupby('timestamp', observed=True)[col].rank(pct=True).astype(np.float32)

META_COLS = ['snapshot_id', 'close_price', 'forward_return_pct', 'result', 'hour']
FEATURE_COLS = [c for c in df.columns if c not in META_COLS + ['timestamp']]
NUMERIC_COLS = [c for c in FEATURE_COLS if c not in ('day_week', 'symbol')]

t0, t1 = df['timestamp'].min(), df['timestamp'].max()
print(f"✅  {len(df):,} filas | {t0.date()} → {t1.date()} | {df['symbol'].nunique()} símbolos")
purge = pd.Timedelta(minutes=HORIZON_CANDLES * CANDLE_MINUTES)

# =====================
# BUCLE WALK-FORWARD
# =====================
folds = []
train_end = t0 + pd.Timedelta(days=INITIAL_TRAIN_DAYS)
fold_id = 0
print(f"\n🚶  WALK-FORWARD | train inicial {INITIAL_TRAIN_DAYS}d, test {TEST_DAYS}d por fold\n")
print(f"{'#':>3} {'TEST_DESDE':>12} {'TEST_HASTA':>12} {'N_TRAIN':>9} {'N_TEST':>8} {'LONG%':>7} {'AUC':>7} {'LOGLOSS':>8} {'DIR_NET%':>9}")

while train_end + purge + pd.Timedelta(days=TEST_DAYS) <= t1 + pd.Timedelta(days=1):
    test_start = train_end + purge
    test_end = train_end + pd.Timedelta(days=TEST_DAYS)

    tr = df[df['timestamp'] <= train_end]
    te = df[(df['timestamp'] > test_start) & (df['timestamp'] <= test_end)]
    # Cap de filas de train: se toman las más recientes
    if len(tr) > TRAIN_MAX_ROWS:
        tr = tr.iloc[-TRAIN_MAX_ROWS:]

    tr_res = tr[tr['result'] != 0]
    te_res = te[te['result'] != 0]
    if len(tr_res) < MIN_TRAIN_RESOLVED or len(te_res) < MIN_TEST_RESOLVED:
        train_end = train_end + pd.Timedelta(days=TEST_DAYS)
        continue

    # Imputación ajustada SOLO con el train del fold (anti-fuga)
    imp = SimpleImputer(strategy='median')
    X_tr = tr_res[FEATURE_COLS].copy()
    X_te = te_res[FEATURE_COLS].copy()
    X_tr[NUMERIC_COLS] = imp.fit_transform(X_tr[NUMERIC_COLS])
    X_te[NUMERIC_COLS] = imp.transform(X_te[NUMERIC_COLS])
    y_tr = (tr_res['result'] == 1).astype(int).values
    y_te = (te_res['result'] == 1).astype(int).values

    model = XGBClassifier(**MODEL_PARAMS)
    model.fit(X_tr, y_tr)
    p_long = model.predict_proba(X_te)[:, 1]

    auc = roc_auc_score(y_te, p_long)
    ll = log_loss(y_te, p_long)
    long_rate = float(y_te.mean())
    # Edge económico crudo: si operaras la dirección predicha en CADA vela resuelta
    side = np.where(p_long >= 0.5, 1, -1)
    fwd = te_res['forward_return_pct'].values.astype(np.float64)
    dir_net = float(np.mean(side * fwd) - FEE_RT_PCT)

    fold_id += 1
    folds.append({
        'fold': fold_id,
        'test_start': str(test_start.date()), 'test_end': str(test_end.date()),
        'n_train': int(len(X_tr)), 'n_test': int(len(X_te)),
        'long_rate': long_rate, 'auc': float(auc), 'log_loss': float(ll),
        'dir_net_pct': dir_net,
    })
    print(f"{fold_id:>3} {str(test_start.date()):>12} {str(test_end.date()):>12} "
          f"{len(X_tr):>9,} {len(X_te):>8,} {long_rate:>6.1%} {auc:>7.4f} {ll:>8.4f} {dir_net:>9.4f}")

    del tr, te, tr_res, te_res, X_tr, X_te, model
    gc.collect()
    train_end = train_end + pd.Timedelta(days=TEST_DAYS)

# =====================
# VEREDICTO
# =====================
if not folds:
    print("\n❌  No se generó ningún fold válido (¿rango de fechas o mínimos?).")
    raise SystemExit(0)

aucs = np.array([f['auc'] for f in folds])
mean_auc, std_auc = float(aucs.mean()), float(aucs.std())
median_auc = float(np.median(aucs))
share_above_051 = float((aucs > 0.51).mean())
share_above_053 = float((aucs > 0.53).mean())
mean_dir_net = float(np.mean([f['dir_net_pct'] for f in folds]))

print("\n" + "=" * 60)
print("📊  RESUMEN WALK-FORWARD (out-of-sample, todos los folds)")
print("=" * 60)
print(f"  Folds evaluados:        {len(folds)}")
print(f"  AUC medio:              {mean_auc:.4f} ± {std_auc:.4f}")
print(f"  AUC mediana:            {median_auc:.4f}")
print(f"  AUC rango:              [{aucs.min():.4f}, {aucs.max():.4f}]")
print(f"  Folds con AUC > 0.51:   {share_above_051:.0%}")
print(f"  Folds con AUC > 0.53:   {share_above_053:.0%}")
print(f"  Dir-net medio/señal:    {mean_dir_net:+.4f}% (operar cada predicción, τ=0.5)")

# Regla de decisión fijada de antemano
if mean_auc >= 0.53 and share_above_051 >= 0.60:
    verdict = "✅  EDGE PLAUSIBLE — vale afinar τ y avanzar a validación económica."
elif mean_auc < 0.515 or share_above_053 < 0.30:
    verdict = "❌  SIN EDGE ESTABLE — el AUC del split único era ruido. No desplegar; cambiar de palanca (objetivo/features/datos)."
else:
    verdict = "🟡  MARGINAL / AMBIGUO — señal débil e inconsistente; no arriesgar capital todavía."
print(f"\n🎯  VEREDICTO: {verdict}")

# Gráfico de AUC por fold
plt.figure(figsize=(10, 4))
xs = [f['fold'] for f in folds]
plt.plot(xs, aucs, marker='o', label='AUC out-of-sample')
plt.axhline(0.50, color='red', ls='--', lw=1, label='Azar (0.50)')
plt.axhline(mean_auc, color='green', ls=':', lw=1, label=f'Media {mean_auc:.3f}')
plt.xticks(xs, [f['test_start'] for f in folds], rotation=45, ha='right', fontsize=7)
plt.ylabel('ROC-AUC')
plt.title('Walk-forward: AUC por ventana temporal')
plt.legend(fontsize=8)
plt.tight_layout()
plt.savefig('walkforward_auc.png', dpi=150)
plt.close()

results = {
    'snapshot_id': SNAPSHOT_ID,
    'config': {'initial_train_days': INITIAL_TRAIN_DAYS, 'test_days': TEST_DAYS,
               'train_max_rows': TRAIN_MAX_ROWS, 'model_params': {k: v for k, v in MODEL_PARAMS.items()}},
    'n_folds': len(folds),
    'mean_auc': mean_auc, 'std_auc': std_auc, 'median_auc': median_auc,
    'min_auc': float(aucs.min()), 'max_auc': float(aucs.max()),
    'share_folds_auc_gt_051': share_above_051, 'share_folds_auc_gt_053': share_above_053,
    'mean_dir_net_pct': mean_dir_net,
    'verdict': verdict,
    'folds': folds,
}
with open('walkforward_results.json', 'w') as f:
    json.dump(results, f, indent=2)
print("\n📦  Guardado: walkforward_results.json + walkforward_auc.png")
