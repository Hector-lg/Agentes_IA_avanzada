"""Selección de checkpointer E6 en la fábrica de la API."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from basecards.api import rutas_presentaciones
from basecards.api.app import crear_app
from basecards.plataforma import aprobacion, auditoria, memoria, rag, semaforo
from basecards.plataforma.config import Settings


def _aislar_backends(monkeypatch) -> None:
    monkeypatch.setattr(auditoria, "usar_postgres", lambda *_a, **_k: False)
    monkeypatch.setattr(aprobacion, "usar_postgres", lambda *_a, **_k: False)
    monkeypatch.setattr(rag, "usar_postgres", lambda *_a, **_k: False)
    monkeypatch.setattr(semaforo, "obtener_semaforo", lambda *_a, **_k: None)


def _app(monkeypatch, *, produccion: bool):
    _aislar_backends(monkeypatch)
    return crear_app(
        Settings(_env_file=None, perfil="S"),
        verificar=lambda *_a, **_k: 1,
        produccion=produccion,
    )


def test_fabrica_perezosa_pasa_el_checkpointer_del_estado(monkeypatch) -> None:
    checkpointer = object()
    creado = {}

    class ServicioFalso:
        def __init__(self, **kwargs):
            creado.update(kwargs)

    monkeypatch.setattr(rutas_presentaciones, "ServicioPresentaciones", ServicioFalso)
    aplicacion = SimpleNamespace(
        state=SimpleNamespace(
            presentaciones=None,
            presentaciones_checkpointer=checkpointer,
        )
    )
    request = SimpleNamespace(app=aplicacion)

    resultado = rutas_presentaciones.servicio_de(request)

    assert isinstance(resultado, ServicioFalso)
    assert creado["checkpointer"] is checkpointer
    assert aplicacion.state.presentaciones is resultado


def test_lifespan_no_crea_saver_sin_flag_aunque_haya_agent_db(monkeypatch) -> None:
    llamadas = []
    monkeypatch.setenv("AGENT_DB_URL", "postgresql://usuario:secreto@host/basecards")
    monkeypatch.setattr(memoria, "crear_checkpointer", lambda *_a, **_k: llamadas.append(True))
    aplicacion = _app(monkeypatch, produccion=False)

    with TestClient(aplicacion):
        pass

    assert llamadas == []


def test_lifespan_crea_y_cierra_saver_falso_con_flag(monkeypatch) -> None:
    llamadas = []

    class ConexionFalsa:
        cerrada = False

        def close(self):
            self.cerrada = True

    saver = SimpleNamespace(conn=ConexionFalsa())

    def crear(settings):
        llamadas.append(settings)
        return saver

    monkeypatch.setenv("AGENT_DB_URL", "postgresql://usuario:secreto@host/basecards")
    monkeypatch.setattr(memoria, "crear_checkpointer", crear)
    aplicacion = _app(monkeypatch, produccion=True)

    with TestClient(aplicacion):
        assert aplicacion.state.presentaciones_checkpointer is saver

    assert llamadas == [aplicacion.state.settings]
    assert saver.conn.cerrada is True
    assert aplicacion.state.presentaciones_checkpointer is None


def test_lifespan_falla_sin_exponer_dsn_y_sigue_en_memoria(monkeypatch, capsys) -> None:
    dsn = "postgresql://usuario:secreto@host/basecards"

    def fallar(_settings):
        raise RuntimeError(dsn)

    monkeypatch.setenv("AGENT_DB_URL", dsn)
    monkeypatch.setattr(memoria, "crear_checkpointer", fallar)
    aplicacion = _app(monkeypatch, produccion=True)

    with TestClient(aplicacion):
        assert aplicacion.state.presentaciones_checkpointer is None

    capturado = capsys.readouterr()
    assert dsn not in capturado.out
    assert dsn not in capturado.err
    assert aplicacion.state.produccion is True
