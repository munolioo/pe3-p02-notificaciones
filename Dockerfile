FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY dev ./dev
ENV DB_RUTA=/data/servicio.db
RUN useradd --create-home app && mkdir /data /copias && chown app /data /copias
USER app
EXPOSE 8000
# Salud de la API. El trabajador (misma imagen) la sustituye por la suya en compose.yaml.
HEALTHCHECK --interval=5s --timeout=2s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/salud/listo')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
