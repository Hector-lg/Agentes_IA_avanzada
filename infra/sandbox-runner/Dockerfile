# sandbox-runner (Manual §4.3.2): el único servicio con acceso al motor de contenedores. Recibe
# solicitudes tipadas de la API por una red interna y lanza un sandbox efímero (bc/sandbox) con
# --network none por cada conversión. No expone puertos al host.
#   docker compose build sandbox-runner
FROM docker:28.5-cli AS docker-cli

FROM python:3.13-slim

COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker

# Solo lo que usa el servicio; las versiones son las de requirements.txt.
RUN pip install --no-cache-dir "fastapi==0.162.7" "pydantic==2.14.3" "uvicorn==0.54.0" "httpx==0.28.1"

WORKDIR /app
COPY src ./src
ENV PYTHONPATH=/app/src

CMD ["python", "-m", "basecards.herramientas.sandbox_runner"]
