"""``DockerSandboxRunner``: línea de ``docker run``, rutas, lista blanca y errores, sin Docker."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from basecards.herramientas.conversion import ConversionError, documento_convertir
from basecards.herramientas.sandbox import DockerSandboxRunner, runner_desde_entorno


@pytest.fixture
def trabajo(tmp_path: Path) -> Path:
    carpeta = tmp_path / "ana" / "t1"
    (carpeta / "borrador").mkdir(parents=True)
    return carpeta


def test_linea_sin_red_y_con_rutas_traducidas(tmp_path, trabajo) -> None:
    runner = DockerSandboxRunner(tmp_path, imagen="bc/sandbox:prueba")
    pptx = trabajo / "borrador" / "deck.pptx"
    linea = runner.comando_docker(
        "soffice", ["--headless", "--outdir", str(trabajo / "publicado"), str(pptx)]
    )

    assert linea[:3] == ["docker", "run", "--rm"]
    assert linea[linea.index("--network") + 1] == "none"
    assert "--read-only" in linea
    assert f"type=bind,src={trabajo.resolve()},dst=/workspace" in linea
    assert linea[-4:] == [
        "--headless",
        "--outdir",
        "/workspace/publicado",
        "/workspace/borrador/deck.pptx",
    ]
    assert linea[linea.index("bc/sandbox:prueba") + 1] == "soffice"


def test_solo_soffice_y_pdftoppm(tmp_path, trabajo) -> None:
    runner = DockerSandboxRunner(tmp_path)
    with pytest.raises(ValueError, match="no permitido"):
        runner.comando_docker("bash", ["-c", str(trabajo)])


def test_rutas_fuera_del_workspace_se_rechazan(tmp_path, trabajo) -> None:
    runner = DockerSandboxRunner(trabajo)
    with pytest.raises(ValueError, match="fuera"):
        runner.comando_docker("pdftoppm", ["-png", str(tmp_path / "otro.pdf")])
    with pytest.raises(ValueError, match="ninguna ruta"):
        runner.comando_docker("pdftoppm", ["-png"])


def test_resultado_y_timeout(tmp_path, trabajo) -> None:
    llamadas = []

    def proceso(linea, **kwargs):
        llamadas.append((linea, kwargs))
        return SimpleNamespace(returncode=0, stdout="x" * 5000, stderr="")

    runner = DockerSandboxRunner(tmp_path, proceso=proceso)
    resultado = runner.ejecutar("pdftoppm", ["-png", str(trabajo / "a.pdf")], timeout_s=9)

    assert resultado.codigo == 0
    assert len(resultado.stdout) == 4000
    assert llamadas[0][1]["timeout"] == 9

    def lento(linea, **kwargs):
        raise subprocess.TimeoutExpired(linea, 9)

    with pytest.raises(TimeoutError):
        DockerSandboxRunner(tmp_path, proceso=lento).ejecutar("soffice", [str(trabajo)])


def test_sin_docker_la_conversion_da_un_error_explicado(tmp_path, trabajo) -> None:
    from pptx import Presentation

    pptx = trabajo / "borrador" / "deck.pptx"
    Presentation().save(pptx)

    def sin_docker(linea, **kwargs):
        raise FileNotFoundError("docker")

    runner = DockerSandboxRunner(tmp_path, proceso=sin_docker)
    with pytest.raises(ConversionError) as exc:
        documento_convertir(pptx, trabajo / "publicado" / "deck.pdf", runner=runner)
    assert "no está disponible" in exc.value.mensaje


def test_runner_desde_entorno(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("BASECARDS_SANDBOX", raising=False)
    assert runner_desde_entorno(tmp_path) is None
    monkeypatch.setenv("BASECARDS_SANDBOX", "docker")
    assert isinstance(runner_desde_entorno(tmp_path), DockerSandboxRunner)
