# Sandbox de conversión (Manual §4.3.3, ADR-10): LibreOffice y poppler, sin red al correr.
#   docker build -t bc/sandbox:0.1.0 infra/sandbox
# basecards.herramientas.sandbox.DockerSandboxRunner lo lanza con --network none,
# --read-only y solo la carpeta del trabajo montada en /workspace.
FROM debian:trixie-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-impress \
        poppler-utils \
        fonts-dejavu-core \
        fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --uid 10001 --create-home sandbox
USER sandbox
ENV HOME=/tmp
WORKDIR /workspace
