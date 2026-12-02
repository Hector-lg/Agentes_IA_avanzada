"""``SandboxRunner`` con Docker: ``soffice`` y ``pdftoppm`` en un contenedor sin red.

Cumple el contrato de ``basecards.herramientas.conversion.SandboxRunner`` (Manual §4.3.3,
ADR-10):

- el contenedor corre con ``--network none``, sistema de archivos de solo lectura y un
  ``/tmp`` en memoria;
- solo se monta la carpeta del trabajo, la más profunda que contiene todas las rutas del
  comando, y debe quedar dentro de ``raiz``;
- las rutas del host se traducen a ``/workspace/...``;
- solo se aceptan ``soffice`` y ``pdftoppm``;
- la salida se trunca y un timeout se vuelve ``TimeoutError``.

La imagen se construye con ``infra/sandbox/Dockerfile``::

    docker build -t bc/sandbox:0.1.0 infra/sandbox

El servicio de presentaciones lo usa cuando ``BASECARDS_SANDBOX=docker`` (la API o el portal
corren en el host y lanzan ``docker run`` directo). Con ``BASECARDS_SANDBOX=servicio`` la API le
pide cada conversión al servicio ``sandbox-runner`` (Manual §4.3.2), el único con acceso al motor
de contenedores, que usa este mismo runner (``basecards.herramientas.sandbox_runner``).
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from basecards.herramientas.conversion import TIMEOUT_CONVERSION_S, ResultadoComando

COMANDOS_PERMITIDOS = frozenset({"soffice", "pdftoppm"})
IMAGEN_POR_DEFECTO = "bc/sandbox:0.1.0"
MONTAJE = PurePosixPath("/workspace")
MAX_SALIDA = 4000

Proceso = Callable[..., Any]


class DockerSandboxRunner:
    """Ejecuta los comandos de conversión en ``docker run`` sin red."""

    def __init__(
        self,
        raiz: Path | str,
        *,
        imagen: str | None = None,
        docker: str = "docker",
        memoria: str = "1g",
        cpus: str = "1",
        proceso: Proceso | None = None,
        fuente_host: str | None = None,
        usuario: str | None = None,
    ) -> None:
        """``fuente_host`` es la ruta de ``raiz`` tal como la ve el motor de Docker. Hace falta
        cuando el runner corre dentro de un contenedor (``sandbox-runner``): el ``--mount`` lo
        resuelve el motor, no este proceso. ``usuario`` fija ``--user``; sin él, en Linux se usa
        el del proceso y, dentro de un contenedor, el de la imagen del sandbox."""
        self.raiz = Path(raiz).expanduser().resolve()
        self.fuente_host = fuente_host.rstrip("/\\") if fuente_host else None
        self.usuario = usuario
        self.imagen = imagen or os.environ.get("SANDBOX_IMAGE") or IMAGEN_POR_DEFECTO
        self.docker = docker
        self.memoria = memoria
        self.cpus = cpus
        self._proceso = proceso or subprocess.run

    def _workspace(self, argumentos: Sequence[str]) -> Path:
        rutas = [Path(a).resolve() for a in argumentos if Path(a).is_absolute()]
        if not rutas:
            raise ValueError("el comando no trae ninguna ruta del workspace")
        for ruta in rutas:
            if not ruta.is_relative_to(self.raiz):
                raise ValueError(f"la ruta {ruta} queda fuera del workspace {self.raiz}")
        carpetas = [r if r.is_dir() else r.parent for r in rutas]
        comun = Path(os.path.commonpath([str(c) for c in carpetas]))
        if not comun.is_relative_to(self.raiz):
            raise ValueError(f"el workspace {comun} queda fuera de {self.raiz}")
        return comun

    def _traducir(self, argumento: str, workspace: Path) -> str:
        if not Path(argumento).is_absolute():
            return argumento
        relativa = Path(argumento).resolve().relative_to(workspace)
        return str(MONTAJE.joinpath(*relativa.parts))

    def comando_docker(self, comando: str, argumentos: Sequence[str]) -> list[str]:
        """La línea de ``docker run`` que ejecutaría ``comando``; sirve para revisarla."""
        if comando not in COMANDOS_PERMITIDOS:
            raise ValueError(f"comando no permitido en el sandbox: {comando}")
        workspace = self._workspace(argumentos)
        usuario: list[str] = []
        if self.usuario:
            usuario = ["--user", self.usuario]
        elif self.fuente_host is None and hasattr(os, "getuid"):
            # En Linux, que los archivos queden del usuario del host.
            usuario = ["--user", f"{os.getuid()}:{os.getgid()}"]
        fuente = str(workspace)
        if self.fuente_host is not None:
            relativa = workspace.relative_to(self.raiz)
            fuente = "/".join([self.fuente_host, *relativa.parts])
        return [
            self.docker,
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,size=256m",
            "--security-opt",
            "no-new-privileges",
            "--cap-drop",
            "ALL",
            "--memory",
            self.memoria,
            "--cpus",
            self.cpus,
            "--env",
            "HOME=/tmp",
            *usuario,
            "--mount",
            f"type=bind,src={fuente},dst={MONTAJE}",
            "--workdir",
            str(MONTAJE),
            self.imagen,
            comando,
            *(self._traducir(a, workspace) for a in argumentos),
        ]

    def ejecutar(
        self,
        comando: str,
        argumentos: Sequence[str],
        *,
        timeout_s: float = TIMEOUT_CONVERSION_S,
    ) -> ResultadoComando:
        linea = self.comando_docker(comando, argumentos)
        try:
            resultado = self._proceso(
                linea, capture_output=True, text=True, timeout=timeout_s, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(f"{comando} excedió {timeout_s:g} s") from exc
        return ResultadoComando(
            codigo=int(resultado.returncode),
            stdout=str(resultado.stdout or "")[-MAX_SALIDA:],
            stderr=str(resultado.stderr or "")[-MAX_SALIDA:],
        )


def runner_desde_entorno(raiz: Path | str) -> Any:
    """El runner según ``BASECARDS_SANDBOX``; sin la variable no hay sandbox.

    - ``docker``: ``docker run`` desde este proceso (API o portal en el host).
    - ``servicio``: cliente HTTP del ``sandbox-runner`` en ``SANDBOX_RUNNER_URL``.
    """
    modo = os.environ.get("BASECARDS_SANDBOX", "").strip().lower()
    if modo == "docker":
        return DockerSandboxRunner(raiz)
    if modo == "servicio":
        from basecards.herramientas.sandbox_runner import ClienteSandboxRunner

        return ClienteSandboxRunner(os.environ.get("SANDBOX_RUNNER_URL") or None)
    return None


__all__ = ["COMANDOS_PERMITIDOS", "DockerSandboxRunner", "runner_desde_entorno"]
