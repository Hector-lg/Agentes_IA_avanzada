"""Servicio ``sandbox-runner`` (Manual §4.3.2) y su cliente para la API.

``sandbox-runner`` es el único servicio con acceso al motor de contenedores. No expone puertos al
host: vive en una red interna de Compose, sin salida a internet, y la API le manda solicitudes
tipadas por HTTP. Para cada solicitud lanza un sandbox efímero con ``DockerSandboxRunner``
(``--network none``, solo lectura y solo la carpeta del trabajo montada), así que las garantías
del sandbox (ADR-10) no cambian: solo cambia quién ejecuta ``docker run``.

    python -m basecards.herramientas.sandbox_runner     # dentro del contenedor sandbox-runner

La API lo usa con ``BASECARDS_SANDBOX=servicio`` y ``SANDBOX_RUNNER_URL``. Las rutas que viajan en
la solicitud son las de la API (``/app/artefactos/presentaciones/...``); el servicio monta la
misma carpeta en la misma ruta y averigua cómo la ve el motor de Docker (``fuente_host``) para
montarla en el sandbox.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from basecards.herramientas.conversion import TIMEOUT_CONVERSION_S, ResultadoComando
from basecards.herramientas.sandbox import COMANDOS_PERMITIDOS, DockerSandboxRunner

URL_POR_DEFECTO = "http://sandbox-runner:8100"
RAIZ_POR_DEFECTO = "/app/artefactos/presentaciones"
PUERTO = 8100
#: Margen sobre el timeout del comando para que la respuesta HTTP no corte antes que el sandbox.
MARGEN_HTTP_S = 15.0


class Solicitud(BaseModel):
    """Solicitud tipada al servicio: un comando de la lista blanca y sus argumentos."""

    comando: str
    argumentos: list[str] = Field(max_length=32)
    timeout_s: float = Field(default=TIMEOUT_CONVERSION_S, gt=0, le=600)


class ClienteSandboxRunner:
    """``SandboxRunner`` de la API: le pide cada comando al servicio ``sandbox-runner``."""

    def __init__(self, url: str | None = None, *, cliente: httpx.Client | None = None) -> None:
        self.url = (url or URL_POR_DEFECTO).rstrip("/")
        self._cliente = cliente

    def ejecutar(
        self,
        comando: str,
        argumentos: Sequence[str],
        *,
        timeout_s: float = TIMEOUT_CONVERSION_S,
    ) -> ResultadoComando:
        if comando not in COMANDOS_PERMITIDOS:
            raise ValueError(f"comando no permitido en el sandbox: {comando}")
        cuerpo = {"comando": comando, "argumentos": list(argumentos), "timeout_s": timeout_s}
        cliente = self._cliente or httpx.Client(timeout=timeout_s + MARGEN_HTTP_S)
        try:
            respuesta = cliente.post(f"{self.url}/ejecutar", json=cuerpo)
        except httpx.TimeoutException as exc:
            raise TimeoutError(f"{comando} excedió {timeout_s:g} s") from exc
        finally:
            if self._cliente is None:
                cliente.close()
        if respuesta.status_code == 504:
            raise TimeoutError(respuesta.json().get("detail") or f"{comando} excedió el tiempo")
        if respuesta.status_code == 400:
            raise ValueError(respuesta.json().get("detail") or "solicitud rechazada")
        respuesta.raise_for_status()
        datos = respuesta.json()
        return ResultadoComando(
            codigo=int(datos["codigo"]),
            stdout=str(datos.get("stdout") or ""),
            stderr=str(datos.get("stderr") or ""),
        )


def fuente_host_desde_docker(
    raiz: str, *, contenedor: str | None = None, docker: str = "docker", proceso: Any = None
) -> str | None:
    """Cómo ve el motor de Docker la carpeta ``raiz`` montada en este contenedor.

    Lee ``docker inspect`` del propio contenedor (su id es el hostname) y devuelve el ``Source``
    del montaje cuyo destino es ``raiz``. None si no se encuentra.
    """
    correr = proceso or subprocess.run
    nombre = contenedor or socket.gethostname()
    resultado = correr(
        [docker, "inspect", "--format", "{{json .Mounts}}", nombre],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if resultado.returncode != 0:
        return None
    try:
        montajes = json.loads(resultado.stdout or "[]")
    except json.JSONDecodeError:
        return None
    destino = raiz.rstrip("/")
    for montaje in montajes or []:
        if str(montaje.get("Destination", "")).rstrip("/") == destino and montaje.get("Source"):
            return str(montaje["Source"])
    return None


def runner_del_servicio(entorno: dict[str, str] | None = None) -> DockerSandboxRunner:
    """El ``DockerSandboxRunner`` que usa el servicio, con la ruta del host resuelta."""
    env = os.environ if entorno is None else entorno
    raiz = env.get("SANDBOX_RAIZ") or RAIZ_POR_DEFECTO
    fuente = env.get("SANDBOX_FUENTE_HOST") or fuente_host_desde_docker(raiz)
    if not fuente:
        raise RuntimeError(
            f"no se encontró cómo ve Docker la carpeta {raiz}; monta la carpeta de artefactos "
            "en esa ruta o fija SANDBOX_FUENTE_HOST"
        )
    return DockerSandboxRunner(
        Path(raiz),
        imagen=env.get("SANDBOX_IMAGE") or None,
        fuente_host=fuente,
        usuario=env.get("SANDBOX_USER") or _dueno(Path(raiz)),
    )


def _dueno(carpeta: Path) -> str | None:
    """``uid:gid`` del dueño de la carpeta de artefactos.

    El sandbox corre con ese usuario para poder escribir el PDF y las miniaturas en las carpetas
    que creó la API (con ``--cap-drop ALL`` ni root escribe en una carpeta ajena).
    """
    try:
        datos = carpeta.stat()
    except OSError:
        return None
    return f"{datos.st_uid}:{datos.st_gid}"


def crear_app(runner: Any) -> Any:
    """API interna del servicio: ``POST /ejecutar`` y ``GET /salud``."""
    from fastapi import FastAPI, HTTPException

    app = FastAPI(title="sandbox-runner", docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/salud")
    def salud() -> dict[str, str]:
        return {"estado": "ok", "imagen": runner.imagen}

    @app.post("/ejecutar")
    def ejecutar(solicitud: Solicitud) -> dict[str, Any]:
        try:
            resultado = runner.ejecutar(
                solicitud.comando, solicitud.argumentos, timeout_s=solicitud.timeout_s
            )
        except ValueError as exc:  # comando fuera de la lista o ruta fuera del workspace
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        return {"codigo": resultado.codigo, "stdout": resultado.stdout, "stderr": resultado.stderr}

    return app


def main() -> None:
    import uvicorn

    uvicorn.run(crear_app(runner_del_servicio()), host="0.0.0.0", port=PUERTO)


if __name__ == "__main__":
    main()


__all__ = [
    "ClienteSandboxRunner",
    "Solicitud",
    "crear_app",
    "fuente_host_desde_docker",
    "runner_del_servicio",
]
