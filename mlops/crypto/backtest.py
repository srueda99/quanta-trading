import json
import pandas as pd
from sqlalchemy import create_engine

print("📊 Iniciando Backtest Base de Quanta...")

# 1. CONEXIÓN A LA BASE DE DATOS
with open('config.json', 'r') as f:
    config = json.load(f)
db = config.get('database', {})
db_url = f"postgresql://{db.get('user', 'postgres')}:{db.get('password', 'postgres')}@{db.get('host', 'localhost')}:{db.get('port', 5432)}"
engine = create_engine(db_url)

# 2. CARGA DE DATOS ESTRATÉGICOS
# Solo traemos las columnas necesarias para no saturar la memoria
query = """
    SELECT symbol, timestamp, regime_detected, bot_direction, result 
    FROM market_metrics 
    ORDER BY timestamp ASC
"""
df = pd.read_sql(query, engine)

if df.empty:
    print("❌ No hay datos en la base de datos para analizar.")
    exit()

# 3. LIMPIEZA DE SEGURIDAD
# Nos aseguramos de que no haya nulos y de que ambos sean enteros para compararlos
df = df.dropna(subset=['result', 'bot_direction']).copy()
df['result'] = df['result'].astype(int)
df['bot_direction'] = df['bot_direction'].astype(int)

# Filtramos cualquier operación donde el bot no haya tomado decisión (0) o el resultado sea nulo (0)
df = df[(df['bot_direction'] != 0) & (df['result'] != 0)].copy()

# 4. LÓGICA DE ACIERTO (WIN RATE)
# Un acierto es cuando la dirección que propuso el bot es exactamente igual a la realidad del mercado
df['is_winner'] = df['bot_direction'] == df['result']

# 5. CÁLCULO DE MÉTRICAS GLOBALES
total_trades = len(df)
winning_trades = df['is_winner'].sum()
losing_trades = total_trades - winning_trades
win_rate = (winning_trades / total_trades) * 100 if total_trades > 0 else 0

# 6. REPORTE EN CONSOLA
print("\n==================================================")
print("📈 REPORTE DE BACKTESTING CORE (BRÚJULA DIRECCIONAL)")
print("==================================================")
print(f"Total Operaciones VIP : {total_trades:,}")
print(f"Aciertos (Ganadoras)  : {winning_trades:,}")
print(f"Fallos (Perdedoras)   : {losing_trades:,}")
print(f"Win Rate Global       : {win_rate:.2f}%")
print("==================================================\n")

# Extra: Desglose rápido por Régimen
print("🔍 DESGLOSE POR RÉGIMEN:")
regime_stats = df.groupby('regime_detected')['is_winner'].agg(
    Operaciones='count',
    Win_Rate=lambda x: (x.mean() * 100)
).round(2)

print(regime_stats.to_string())

# Extra: Desglose rápido por Símbolo (Top 5 con más operaciones)
print("\n🔍 TOP 5 SÍMBOLOS CON MÁS OPERACIONES:")
symbol_stats = df.groupby('symbol')['is_winner'].agg(
    Operaciones='count',
    Win_Rate=lambda x: (x.mean() * 100)
).sort_values(by='Operaciones', ascending=False).head(5).round(2)

print(symbol_stats.to_string())
print("\n==================================================")