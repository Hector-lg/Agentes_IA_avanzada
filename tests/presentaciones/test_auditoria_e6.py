"""Adaptador idempotente entre la bitácora E6 y la auditoría común."""

from __future__ import annotations

from pathlib import Path

from basecards.presentaciones.bitacora import BitacoraJSONL, RegistroDecisionCompuesto
from basecards.presentaciones.servicio import ServicioPresentaciones


class EjecutorSinTrabajo:
    def submit(self, _fn, *_args, **_kwargs):
        return None


def _evento(**cambios):
    evento = {
        "id": "usr-1:trabajo-1:presentaciones:publicacion",
        "run_id": "usr-1:trabajo-1:presentaciones",
        "tipo": "aprobacion_publicacion",
        "decision": "aprobar",
        "actor": "ana",
        "agente": "presentaciones",
        "actuando_por": "svc-agente-presentaciones",
        "propietario": "ana",
        "skill": "seguimiento-cosechas",
        "version": "1.2.0",
        "archivo": "seguimiento-cosechas.pptx",
        "comentarios": "Comentario completo que debe quedar en el JSONL.",
        "timestamp": "2026-01-01T12:00:00Z",
    }
    evento.update(cambios)
    return evento


def test_adaptador_audita_solo_eventos_nuevos_y_conserva_comentario(tmp_path: Path) -> None:
    bitacora = BitacoraJSONL(tmp_path / "bitacora.jsonl")
    auditoria: list[dict] = []
    adaptador = RegistroDecisionCompuesto(bitacora, auditoria.append)
    evento = _evento()

    primero = adaptador.registrar(evento)
    duplicado = adaptador.registrar(evento)

    assert duplicado == primero
    assert len(bitacora.eventos()) == 1
    assert len(auditoria) == 1
    assert bitacora.eventos()[0]["comentarios"] == evento["comentarios"]
    fila = auditoria[0]
    assert fila["run_id"] == evento["run_id"]
    assert fila["usuario"] == "ana"
    assert fila["agente"] == "presentaciones"
    assert fila["actuando_por"] == "svc-agente-presentaciones"
    assert fila["herramienta"] == "presentaciones"
    assert fila["entrada"]["propietario"] == "ana"
    assert fila["entrada"]["skill"] == "seguimiento-cosechas"
    assert fila["entrada"]["version"] == "1.2.0"
    assert fila["entrada"]["archivo"] == "seguimiento-cosechas.pptx"
    assert fila["salida"]["decision"] == "aprobar"
    assert fila["salida"]["comentarios"] == evento["comentarios"]
    assert fila["decision"]["permitida"] is True

    adaptador.registrar(_evento(id="usr-1:trabajo-1:presentaciones:rechazo", decision="rechazar"))
    assert len(auditoria) == 2
    assert auditoria[1]["decision"]["permitida"] is False


def test_servicio_reutiliza_el_mismo_registrador_en_ambos_modos(tmp_path: Path) -> None:
    auditoria: list[dict] = []
    servicio = ServicioPresentaciones(
        raiz=tmp_path,
        ejecutor=EjecutorSinTrabajo(),
        registrador_auditoria=auditoria.append,
    )

    llm = servicio._fabrica("llm")
    plantilla = servicio._fabrica("plantilla")

    assert llm.registrar_decision.__self__ is plantilla.registrar_decision.__self__
    assert llm.registrar_decision.__self__ is servicio._registrador_decision
