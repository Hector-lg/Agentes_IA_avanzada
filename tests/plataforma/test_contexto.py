"""RunContext y thread_id (Manual §4.6.1).

La identidad viaja en el config. Dos ejecuciones distintas no comparten hilo.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from pydantic import ValidationError

from basecards.plataforma import RunContext, config_loop, thread_id
from basecards.plataforma.config import Settings
from basecards.plataforma.contexto import contexto_desde_config


def _settings() -> Settings:
    return Settings(_env_file=None, perfil="S")


def _contexto(**cambios) -> RunContext:
    datos: dict = {
        "run_id": UUID("00000000-0000-0000-0000-000000000001"),
        "user_id": "analista-1",
        "roles": ["analista"],
        "area": "data-science-cards",
        "session_id": UUID("00000000-0000-0000-0000-000000000002"),
        "agente": "copiloto",
        "actuando_por": "svc-agente-copiloto",
    }
    datos.update(cambios)
    return RunContext(**datos)


def test_thread_id_une_usuario_sesion_y_agente() -> None:
    ctx = _contexto()
    assert thread_id(ctx.user_id, ctx.session_id, ctx.agente) == (
        f"{ctx.user_id}:{ctx.session_id}:{ctx.agente}"
    )


def test_dos_runcontext_distintos_generan_thread_id_distintos() -> None:
    base = _contexto()
    otro_usuario = _contexto(user_id="analista-2")
    otra_sesion = _contexto(session_id=UUID("00000000-0000-0000-0000-000000000099"))
    otro_agente = _contexto(agente="soporte", actuando_por="svc-agente-soporte")
    hilo = thread_id(base.user_id, base.session_id, base.agente)
    assert hilo != thread_id(otro_usuario.user_id, otro_usuario.session_id, otro_usuario.agente)
    assert hilo != thread_id(otra_sesion.user_id, otra_sesion.session_id, otra_sesion.agente)
    assert hilo != thread_id(otro_agente.user_id, otro_agente.session_id, otro_agente.agente)
    assert hilo == thread_id(base.user_id, str(base.session_id), base.agente)


def test_runcontext_rechaza_agente_desconocido() -> None:
    with pytest.raises(ValidationError):
        _contexto(agente="supervisor")


def test_contexto_desde_config_reconstruye_el_modelo() -> None:
    ctx = _contexto()
    config = {"configurable": {"contexto": ctx.model_dump(mode="json")}}
    assert contexto_desde_config(config) == ctx
    assert contexto_desde_config({"configurable": {"contexto": ctx}}) == ctx


def test_contexto_desde_config_sin_datos_validos_devuelve_none() -> None:
    assert contexto_desde_config(None) is None
    assert contexto_desde_config({}) is None
    assert contexto_desde_config({"configurable": {"contexto": {"agente": "no"}}}) is None


def test_config_loop_publica_el_runcontext_sin_subirlo_de_nivel() -> None:
    ctx = _contexto()
    config = config_loop(_settings(), contexto=ctx)
    assert config["configurable"]["user_id"] == ctx.user_id
    assert config["configurable"]["roles"] == ["analista"]
    assert config["configurable"]["area"] == ctx.area
    assert config["configurable"]["session_id"] == str(ctx.session_id)
    assert config["configurable"]["agente"] == "copiloto"
    assert config["configurable"]["actuando_por"] == ctx.actuando_por
    assert config["configurable"]["run_id"] == str(ctx.run_id)
    assert config["configurable"]["thread_id"] == thread_id(ctx.user_id, ctx.session_id, ctx.agente)
    assert contexto_desde_config(config) == ctx
    assert "user_id" not in config
    assert "contexto" not in config
