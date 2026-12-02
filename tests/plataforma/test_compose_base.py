"""Pruebas del compose base (issue 05).

No levantan Docker. Comprueban etiquetas fijas, que Postgres, Redis y Ollama
no publican puertos, y que ``.env.example`` cubre ``Settings`` con placeholders.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import SecretStr

from basecards.plataforma.config import Settings

RAIZ = Path(__file__).resolve().parents[2]

IMAGENES = {
    "postgres": "pgvector/pgvector:0.8.7-pg17-trixie",
    "redis": "redis:8.10.3",
    "ollama": "ollama/ollama:0.40.16",
}
IMAGEN_KEYCLOAK = "quay.io/keycloak/keycloak:26.8.2"

#: secretos del ejemplo. El de Streamlit pide longitud; sigue siendo placeholder.
_PLACEHOLDER_CORTO = "_".join(("cambiar", "me"))  # noqa: FLY002

PLACEHOLDERS = {
    "POSTGRES_PASSWORD": _PLACEHOLDER_CORTO,
    "KC_ADMIN_PASSWORD": _PLACEHOLDER_CORTO,
    "OIDC_CLIENT_SECRET": _PLACEHOLDER_CORTO,
    "STREAMLIT_COOKIE_SECRET": "x" * 32,
}

_DIGEST = re.compile(r"^[A-Za-z0-9./_:-]+@sha256:[0-9a-f]{64}$")


def _yaml(nombre: str) -> dict:
    return yaml.safe_load((RAIZ / nombre).read_text(encoding="utf-8"))


def _env_example() -> dict[str, str]:
    valores: dict[str, str] = {}
    for linea in (RAIZ / ".env.example").read_text(encoding="utf-8").splitlines():
        texto = linea.strip()
        if not texto or texto.startswith("#") or "=" not in texto:
            continue
        clave, _, resto = texto.partition("=")
        valores[clave.strip()] = resto.split("#", 1)[0].strip()
    return valores


def test_imagenes_y_red_interna() -> None:
    compose = _yaml("docker-compose.yml")
    servicios = compose["services"]

    for nombre, imagen in IMAGENES.items():
        assert servicios[nombre]["image"] == imagen
        assert "ports" not in servicios[nombre]

    assert servicios["ollama"]["profiles"] == ["llm-docker"]
    assert servicios["ollama"]["networks"] == ["backend"]
    assert servicios["ollama-pull"]["image"] == IMAGENES["ollama"]
    assert servicios["ollama-pull"]["profiles"] == ["setup"]
    assert servicios["ollama-pull"]["networks"] == ["egress"]
    assert compose["networks"]["backend"]["internal"] is True
    assert "pgdata" in compose["volumes"]
    assert "ollama-models" in compose["volumes"]

    keycloak = servicios["keycloak"]
    assert keycloak["image"] == IMAGEN_KEYCLOAK
    assert keycloak["ports"] == ["${BIND_ADDR:-127.0.0.1}:8080:8080"]
    assert keycloak["networks"] == ["frontend", "backend"]
    assert keycloak["environment"]["DEV_USER_PASSWORD"] == "${DEV_USER_PASSWORD}"
    assert keycloak["environment"]["JAVA_OPTS_KC_HEAP"] == "-Xms256m -Xmx768m"
    assert "ports" not in servicios["keycloak-db-init"]
    assert servicios["keycloak-db-init"]["networks"] == ["backend"]


def test_init_sql_montado_y_roles() -> None:
    postgres = _yaml("docker-compose.yml")["services"]["postgres"]
    montajes = postgres["volumes"]
    assert any(str(m).endswith("init.sql:ro") for m in montajes)

    sql = (RAIZ / "infra" / "postgres" / "init.sql").read_text(encoding="utf-8")
    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql
    assert "CREATE ROLE bc_app" in sql
    assert "CREATE ROLE bc_agente" in sql
    assert "GRANT CREATE ON SCHEMA public TO bc_app" in sql
    assert "GRANT CREATE ON SCHEMA public TO bc_agente" not in sql
    assert "CREATE DATABASE keycloak" in sql


def test_overrides() -> None:
    gpu = _yaml("compose.gpu.yaml")
    dispositivos = gpu["services"]["ollama"]["deploy"]["resources"]["reservations"]["devices"]
    assert dispositivos[0]["driver"] == "nvidia"
    assert "gpu" in dispositivos[0]["capabilities"]

    ligero = _yaml("compose.ligero.yaml")
    heap = ligero["services"]["keycloak"]["environment"]["JAVA_OPTS_KC_HEAP"]
    assert heap == "-Xms256m -Xmx512m"

    host = _yaml("compose.ollama-host.yaml")
    assert host["x-ollama-host"]["extra_hosts"] == ["host.docker.internal:host-gateway"]
    assert host["services"] in ({}, None)


def test_env_example_cubre_settings_sin_secretos_reales() -> None:
    valores = _env_example()
    claves = {nombre.upper() for nombre in Settings.model_fields}
    faltan = claves - valores.keys()
    assert not faltan

    for nombre, campo in Settings.model_fields.items():
        if campo.annotation is SecretStr:
            assert valores[nombre.upper()] == PLACEHOLDERS[nombre.upper()]

    assert "cambiar_me" in valores["APP_DB_URL"]
    assert "cambiar_me" in valores["AGENT_DB_URL"]
    assert valores["COMPOSE_PROFILES"] == "llm-docker"
    assert valores["DEV_USER_PASSWORD"] == _PLACEHOLDER_CORTO
    assert not any(v and len(v) > 80 for v in valores.values())


def test_images_lock_tiene_digests() -> None:
    lineas = [
        linea.strip()
        for linea in (RAIZ / "infra" / "images.lock").read_text(encoding="utf-8").splitlines()
        if linea.strip() and not linea.strip().startswith("#")
    ]
    assert len(lineas) == 4
    assert all(_DIGEST.match(linea) for linea in lineas)
    texto = "\n".join(lineas)
    for imagen in (*IMAGENES.values(), IMAGEN_KEYCLOAK):
        assert imagen in texto


def test_makefile_tiene_los_objetivos() -> None:
    texto = (RAIZ / "Makefile").read_text(encoding="utf-8")
    objetivos = (
        "modelos",
        "up",
        "up-ligero",
        "up-ligero-host",
        "down",
        "logs",
        "init",
        "smoke",
    )
    for objetivo in objetivos:
        assert f"{objetivo}:" in texto
    assert "--wait keycloak" in texto


def test_servicio_api() -> None:
    api = _yaml("docker-compose.yml")["services"]["api"]
    assert api["build"] == "."
    assert api["image"] == "bc/api:0.1.0"
    assert api["env_file"] == ".env"
    assert api["ports"] == ["${BIND_ADDR:-127.0.0.1}:8000:8000"]
    assert api["networks"] == ["frontend", "backend", "sandbox"]
    for servicio in ("postgres", "redis", "keycloak"):
        assert api["depends_on"][servicio]["condition"] == "service_healthy"
    assert api["depends_on"]["sandbox-runner"]["required"] is False

    entorno = api["environment"]
    assert entorno["OLLAMA_BASE_URL"] == "${OLLAMA_BASE_URL:-http://ollama:11434}"
    assert entorno["OIDC_JWKS_URL"] == (
        "http://keycloak:8080/realms/basecards/protocol/openid-connect/certs"
    )
    for clave, valor in entorno.items():
        if any(marca in clave.upper() for marca in ("PASSWORD", "SECRET", "TOKEN")):
            assert str(valor).startswith("${")
    texto = "\n".join(f"{clave}={valor}" for clave, valor in entorno.items())
    assert _PLACEHOLDER_CORTO not in texto

    dockerfile = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
    assert "basecards.api.app:app" in dockerfile


def test_servicio_sandbox_runner() -> None:
    """Manual 4.3.2: el único con el socket de Docker, sin puertos y en una red interna."""
    compose = _yaml("docker-compose.yml")
    runner = compose["services"]["sandbox-runner"]
    assert compose["networks"]["sandbox"]["internal"] is True
    assert runner["networks"] == ["sandbox"]
    assert "ports" not in runner
    assert "/var/run/docker.sock:/var/run/docker.sock" in runner["volumes"]
    assert runner["environment"]["SANDBOX_RAIZ"] == "/app/artefactos/presentaciones"
    con_socket = [
        nombre
        for nombre, servicio in compose["services"].items()
        if any("docker.sock" in str(v) for v in servicio.get("volumes", []))
    ]
    assert con_socket == ["sandbox-runner"]
    api = compose["services"]["api"]["environment"]
    assert api["BASECARDS_SANDBOX"] == "${BASECARDS_SANDBOX:-servicio}"
    assert api["SANDBOX_RUNNER_URL"] == "http://sandbox-runner:8100"
