FROM python:3.11-slim

# Variables de entorno para debug
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
# Se instalan las dependencias del sistema
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*
# Directorio de trabajo
WORKDIR /app
# Se copia el archivo con las dependencias
COPY requirements.txt .
# Se instalan las dependencias de Python
RUN pip install --no-cache-dir -r requirements.txt
# Se copia el resto del código
COPY . .
# Healthcheck para verificar que el bot está vivo
HEALTHCHECK --interval=120s --timeout=10s --retries=3 \
    CMD python3 -c "import os,time; exit(0 if os.path.exists('/app/heartbeat.txt') and (time.time() - os.path.getmtime('/app/heartbeat.txt')) < 300 else 1)"
# Comando para ejecutar el bot
CMD ["python3", "main.py"]
