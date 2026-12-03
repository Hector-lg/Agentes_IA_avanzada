"""Servicio ``sandbox-runner`` y su cliente, sin Docker: HTTP simulado y ``docker inspect`` falso."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from basecards.herramientas.conversion import ResultadoComando
from basecards.herramientas.sandbox import DockerSandboxRunner, runner_desde_entorno
from basecards.herramientas.sandbox_runner import (
    ClienteSandboxRunner,
    crear_app,
    fuente_host_desde_docker,
    runner_del_servicio,
)


class RunnerFalso:
    imagen = "bc/sandbox:prueba"

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.llamadas: list[tuple[str, list[str], float]] = []

    def ejecutar(self, comando, argumentos, *, timeout_s):
        self.llamadas.append((comando, list(argumentos), timeout_s))
        if self.error:
            raise self.error
        return ResultadoComando(codigo=0, stdout="listo", stderr="")


def cliente_contra(app) -> ClienteSandboxRunner:
    """Cliente cuyo transporte HTTP es la app del servicio en memoria."""
    return ClienteSandboxRunner("http://sandbox-runner:8100", cliente=TestClient(app))


def test_el_cliente_manda_la_solicitud_y_lee_el_resultado() -> None:
    runner = RunnerFalso()
    resultado = cliente_contra(crear_app(runner)).ejecutar(
        "pdftoppm", ["-png", "/w/a.pdf", "/w/d"], timeout_s=30
    )

    assert resultado == ResultadoComando(codigo=0, stdout="listo", stderr="")
    assert runner.llamadas == [("pdftoppm", ["-png", "/w/a.pdf", "/w/d"], 30)]


def test_el_cliente_rechaza_comandos_fuera_de_la_lista_sin_llamar() -> None:
    runner = RunnerFalso()
    with pytest.raises(ValueError):
        cliente_contra(crear_app(runner)).ejecutar("bash", ["-c", "id"])
    assert runner.llamadas == []


def test_errores_del_servicio_vuelven_como_excepciones() -> None:
    fuera = cliente_contra(crear_app(RunnerFalso(ValueError("ruta fuera del workspace"))))
    with pytest.raises(ValueError, match="fuera del workspace"):
        fuera.ejecutar("soffice", ["/etc/passwd"])

    lento = cliente_contra(crear_app(RunnerFalso(TimeoutError("soffice excedió 5 s"))))
    with pytest.raises(TimeoutError, match="excedió"):
        lento.ejecutar("soffice", ["a.pptx"], timeout_s=5)


def test_timeout_de_red_es_timeout() -> None:
    def transporte(_solicitud: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("sin respuesta")

    cliente = ClienteSandboxRunner(cliente=httpx.Client(transport=httpx.MockTransport(transporte)))
    with pytest.raises(TimeoutError):
        cliente.ejecutar("soffice", ["a.pptx"], timeout_s=1)


def test_el_servicio_valida_la_solicitud() -> None:
    http = TestClient(crear_app(RunnerFalso()))
    assert http.get("/salud").json() == {"estado": "ok", "imagen": "bc/sandbox:prueba"}
    assert (
        http.post("/ejecutar", json={"comando": "soffice", "argumentos": ["x"] * 40}).status_code
        == 422
    )
    assert (
        http.post(
            "/ejecutar", json={"comando": "soffice", "argumentos": [], "timeout_s": 9999}
        ).status_code
        == 422
    )


def _inspect(montajes, codigo: int = 0):
    def correr(linea, **_):
        assert linea[:2] == ["docker", "inspect"]
        return SimpleNamespace(returncode=codigo, stdout=json.dumps(montajes), stderr="")

    return correr


def test_fuente_host_desde_el_montaje_del_contenedor() -> None:
    montajes = [
        {"Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock"},
        {
            "Source": "C:\\repo\\artefactos\\presentaciones",
            "Destination": "/app/artefactos/presentaciones",
        },
    ]
    fuente = fuente_host_desde_docker(
        "/app/artefactos/presentaciones/", contenedor="abc", proceso=_inspect(montajes)
    )
    assert fuente == "C:\\repo\\artefactos\\presentaciones"
    assert fuente_host_desde_docker("/otra", contenedor="abc", proceso=_inspect(montajes)) is None
    assert fuente_host_desde_docker("/x", contenedor="abc", proceso=_inspect([], 1)) is None


def test_runner_del_servicio_monta_la_ruta_del_host(tmp_path: Path) -> None:
    trabajo = tmp_path / "ana" / "t1"
    trabajo.mkdir(parents=True)
    runner = runner_del_servicio(
        {"SANDBOX_RAIZ": str(tmp_path), "SANDBOX_FUENTE_HOST": "/host/presentaciones/"}
    )

    assert isinstance(runner, DockerSandboxRunner)
    datos = tmp_path.stat()
    assert runner.usuario == f"{datos.st_uid}:{datos.st_gid}"
    linea = runner.comando_docker("soffice", [str(trabajo / "a.pptx")])
    assert "type=bind,src=/host/presentaciones/ana/t1,dst=/workspace" in linea
    assert linea[linea.index("--user") + 1] == runner.usuario


def test_runner_del_servicio_sin_fuente_no_arranca(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "basecards.herramientas.sandbox_runner.fuente_host_desde_docker", lambda _raiz: None
    )
    with pytest.raises(RuntimeError, match="SANDBOX_FUENTE_HOST"):
        runner_del_servicio({"SANDBOX_RAIZ": str(tmp_path)})


def test_modo_servicio_usa_el_cliente(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("BASECARDS_SANDBOX", "servicio")
    monkeypatch.setenv("SANDBOX_RUNNER_URL", "http://otro:9000/")
    runner = runner_desde_entorno(tmp_path)
    assert isinstance(runner, ClienteSandboxRunner)
    assert runner.url == "http://otro:9000"
