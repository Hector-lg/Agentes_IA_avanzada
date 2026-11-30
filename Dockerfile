FROM python:3.13-slim

# LightGBM (MPDC) carga el runtime de OpenMP al importarse y la imagen slim no lo trae
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
ENV PYTHONPATH=/app/src

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "basecards.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
