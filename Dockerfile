FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencias (todas son Python puro: no hace falta compilador)
COPY requirements.txt .
RUN pip install -r requirements.txt

# Código
COPY . .

# El programa NO corre como administrador dentro del contenedor
RUN useradd --create-home --uid 10001 app && chown -R app:app /app
USER app

EXPOSE 8080

# IMPORTANTE: 1 solo worker. Los trabajos viven en este proceso (ver MANUAL_DE_USUARIO.md).
# $PORT lo pone Railway al arrancar (lo lee gunicorn.conf.py). El registro sale en JSON: ver docs/railway.md.
CMD ["gunicorn", "wsgi:app", "-c", "gunicorn.conf.py"]
