FROM python:3.10-slim

# Variables de entorno para debug
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
# Directorio de trabajo
WORKDIR /app
# Se copia el archivo con las dependencias
COPY requirements.txt .
# Se instalan las dependencias de Python
RUN pip install --no-cache-dir -r requirements.txt
# Se copia el resto del código
COPY . .
# Comando para ejecutar el bot
CMD ["python3", "src/main.py"]
