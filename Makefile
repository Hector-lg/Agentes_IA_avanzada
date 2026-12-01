# Atajos del Anexo D (Manual Técnico). En Windows sin GNU Make, usar el
# comando `docker compose` indicado en cada objetivo.
#
# Ollama nativo (opción B): `make modelos` llena el volumen de Docker, no el
# Ollama del host. En el host: ollama pull qwen3.5:9b y ollama pull qwen3-embedding:0.6b

COMPOSE := docker compose -f docker-compose.yml

.PHONY: modelos up up-ligero up-ligero-host down logs init smoke eval-llm demo verificar-auditoria indexar-docs

# docker compose --profile setup run --rm ollama-pull
modelos:
	$(COMPOSE) --profile setup run --rm ollama-pull

# docker compose -f docker-compose.yml -f compose.gpu.yaml up -d
up:
	$(COMPOSE) -f compose.gpu.yaml up -d

# docker compose -f docker-compose.yml -f compose.ligero.yaml up -d
up-ligero:
	$(COMPOSE) -f compose.ligero.yaml up -d

# PowerShell: $env:COMPOSE_PROFILES=''; docker compose -f docker-compose.yml -f compose.ligero.yaml -f compose.ollama-host.yaml up -d
up-ligero-host:
	COMPOSE_PROFILES= $(COMPOSE) -f compose.ligero.yaml -f compose.ollama-host.yaml up -d

# docker compose -f docker-compose.yml down
down:
	$(COMPOSE) down

# docker compose -f docker-compose.yml logs -f
logs:
	$(COMPOSE) logs -f

# docker compose -f docker-compose.yml up -d --wait keycloak
# python -m basecards.plataforma.rag
# Alembic y el entrenamiento no viven en este objetivo. Si no hay tabla o no
# responde el servidor de embeddings, indexar-docs avisa y sale 0.
init:
	$(COMPOSE) up -d --wait keycloak
	@echo "init: realm basecards importado al arrancar keycloak."
	python -m basecards.plataforma.rag
	@echo "init: sin Alembic ni entrenamiento en este objetivo."

# python -m basecards.plataforma.rag
indexar-docs:
	python -m basecards.plataforma.rag

# python scripts/smoke.py
# Manual §4.13.7, filas de plataforma. Sin API, Keycloak u Ollama la prueba
# queda OMITIDO y el objetivo sale 0.
smoke:
	python scripts/smoke.py

# python evals/copiloto/correr.py
# Tres corridas por caso. Sin Ollama avisa y sale 0.
eval-llm:
	python evals/copiloto/correr.py

# docker compose -f docker-compose.yml --profile e2 run --rm mpdc
# E1 → E2 → E3 con FECHA_CORTE: scoring, Postgres, evento en Redis y K-01. Requiere `make up`,
# el Parquet del corte (python -m basecards.ingesta) y el champion (python -m basecards.modelo.entrenar).
# Sin Docker: python -m basecards.modelo.demo --corte 202609 (solo Parquet y JSON).
demo:
	$(COMPOSE) --profile e2 run --rm mpdc

# python -m basecards.seguridad verificar-auditoria
verificar-auditoria:
	python -m basecards.seguridad verificar-auditoria
