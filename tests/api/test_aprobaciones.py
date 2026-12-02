"""``POST /aprobaciones/{id}`` (issue 13).

La identidad sale del JWT. El grafo de la prueba se registra en el proceso;
el stub de ``/copiloto/preguntar`` no lo carga solo.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from basecards.plataforma.aprobacion import (
    encolar,
    esperar_aprobacion,
    pausa_de,
    registrar_grafo,
    reiniciar_aprobaciones,
    ruta_si_aprueba,
)
from basecards.plataforma.auditoria import reiniciar_auditoria
from basecards.plataforma.policy import reiniciar_politica


def _cabecera(credencial: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credencial}"}


def _grafo(publicados: list[str]):
    def proponer(_estado: dict[str, Any]) -> dict[str, Any]:
        return {"propuesto": True}

    def publicar(_estado: dict[str, Any]) -> dict[str, Any]:
        publicados.append("publicar")
        return {"publicado": True}

    grafo = StateGraph(dict)
    grafo.add_node("proponer", proponer)
    grafo.add_node(
        "esperar_aprobacion",
        esperar_aprobacion(rol_requerido="analista", agente="tarea"),
    )
    grafo.add_node("publicar", publicar)
    grafo.add_edge(START, "proponer")
    grafo.add_edge("proponer", "esperar_aprobacion")
    grafo.add_conditional_edges(
        "esperar_aprobacion",
        ruta_si_aprueba,
        {"aprobar": "publicar", "terminar": END},
    )
    grafo.add_edge("publicar", END)
    compilado = grafo.compile(checkpointer=MemorySaver())
    hilo = f"hilo-api-{uuid4().hex}"
    pausa = compilado.invoke({}, {"configurable": {"thread_id": hilo}})
    return compilado, pausa_de(pausa) or {}


def setup_function() -> None:
    reiniciar_aprobaciones()
    reiniciar_auditoria()
    reiniciar_politica()


def test_aprobar_reanuda_y_el_body_no_elige_quien_decide(fabrica, firmar) -> None:
    publicados: list[str] = []
    grafo, pausa = _grafo(publicados)
    with fabrica() as cliente:
        fila = encolar(pausa)
        registrar_grafo("tarea", grafo)
        respuesta = cliente.post(
            f"/aprobaciones/{fila['id']}",
            json={"decision": "aprobar", "user_id": "otro", "roles": ["admin"]},
            headers=_cabecera(firmar()),
        )
    assert respuesta.status_code == 200
    assert respuesta.json() == {
        "id": fila["id"],
        "decision": "aprobar",
        "estado": "aprobada",
    }
    assert publicados == ["publicar"]


def test_un_rol_sin_permiso_responde_403(fabrica, firmar) -> None:
    publicados: list[str] = []
    grafo, pausa = _grafo(publicados)
    with fabrica() as cliente:
        fila = encolar(pausa)
        registrar_grafo("tarea", grafo)
        respuesta = cliente.post(
            f"/aprobaciones/{fila['id']}",
            json={"decision": "aprobar"},
            headers=_cabecera(firmar(roles=["auditor"])),
        )
    assert respuesta.status_code == 403
    assert publicados == []


def test_una_aprobacion_ya_resuelta_responde_409(fabrica, firmar) -> None:
    publicados: list[str] = []
    grafo, pausa = _grafo(publicados)
    credencial = firmar()
    with fabrica() as cliente:
        fila = encolar(pausa)
        registrar_grafo("tarea", grafo)
        primera = cliente.post(
            f"/aprobaciones/{fila['id']}",
            json={"decision": "rechazar", "comentarios": "no cuadra la evidencia"},
            headers=_cabecera(credencial),
        )
        segunda = cliente.post(
            f"/aprobaciones/{fila['id']}",
            json={"decision": "aprobar"},
            headers=_cabecera(credencial),
        )
    assert primera.status_code == 200
    assert primera.json()["estado"] == "rechazada"
    assert segunda.status_code == 409
    assert publicados == []


def test_sin_grafo_registrado_responde_503(fabrica, firmar) -> None:
    _grafo_compilado, pausa = _grafo([])
    del _grafo_compilado
    with fabrica() as cliente:
        fila = encolar(pausa)
        respuesta = cliente.post(
            f"/aprobaciones/{fila['id']}",
            json={"decision": "aprobar"},
            headers=_cabecera(firmar()),
        )
    assert respuesta.status_code == 503


def test_rechazar_sin_comentario_responde_422(fabrica, firmar) -> None:
    publicados: list[str] = []
    grafo, pausa = _grafo(publicados)
    with fabrica() as cliente:
        fila = encolar(pausa)
        registrar_grafo("tarea", grafo)
        respuesta = cliente.post(
            f"/aprobaciones/{fila['id']}",
            json={"decision": "rechazar"},
            headers=_cabecera(firmar()),
        )
    assert respuesta.status_code == 422
    assert publicados == []
    assert obtener_estado(fila["id"]) == "pendiente"


def obtener_estado(aprobacion_id: str) -> str:
    from basecards.plataforma.aprobacion import obtener

    fila = obtener(aprobacion_id)
    assert fila is not None
    return str(fila["estado"])


def test_la_bandeja_filtra_por_rol_y_guarda_el_comentario(fabrica, firmar) -> None:
    from basecards.plataforma.aprobacion import obtener

    publicados: list[str] = []
    grafo, pausa = _grafo(publicados)
    with fabrica() as cliente:
        fila = encolar(pausa)
        registrar_grafo("tarea", grafo)
        bandeja = cliente.get("/aprobaciones", headers=_cabecera(firmar()))
        ajena = cliente.get(
            "/aprobaciones",
            headers=_cabecera(firmar(roles=["lider_riesgo"])),
        )
        auditor = cliente.get(
            "/aprobaciones",
            headers=_cabecera(firmar(roles=["auditor"])),
        )
        detalle = cliente.get(
            f"/aprobaciones/{fila['id']}",
            headers=_cabecera(firmar()),
        )
        rechazada = cliente.post(
            f"/aprobaciones/{fila['id']}",
            json={"decision": "rechazar", "comentarios": "falta evidencia"},
            headers=_cabecera(firmar()),
        )
    assert bandeja.status_code == 200
    assert [item["id"] for item in bandeja.json()] == [fila["id"]]
    assert bandeja.json()[0]["creado_en"]
    assert ajena.json() == []
    assert [item["id"] for item in auditor.json()] == [fila["id"]]
    assert detalle.status_code == 200
    assert detalle.json()["payload"]["rol_requerido"] == "analista"
    assert detalle.json()["thread_id"] == fila["thread_id"]
    assert rechazada.status_code == 200
    guardada = obtener(fila["id"])
    assert guardada is not None
    assert guardada["comentarios"] == "falta evidencia"
    assert publicados == []


def test_decision_desconocida_responde_422(fabrica, firmar) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post(
            f"/aprobaciones/{uuid4()}",
            json={"decision": "mas_tarde"},
            headers=_cabecera(firmar()),
        )
    assert respuesta.status_code == 422
