"""Rutas del Copiloto (issue 08) y la reanudación de aprobaciones (issue 13).

La identidad sale del JWT. Un hilo de otro usuario responde 404.
Una aprobación desconocida responde 404; el detalle de la cola está en
``tests/api/test_aprobaciones.py``.
"""

from __future__ import annotations

import time
from typing import Any
from uuid import uuid4

from basecards.plataforma.aprobacion import listar, reiniciar_aprobaciones
from basecards.plataforma.llm import LLMError


def _cabecera(credencial: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {credencial}"}


def _ventana_insuficiente(_settings: Any, cliente: Any = None) -> int:
    raise LLMError(
        "LLM_CTX_INSUFICIENTE",
        "El servidor asignó una ventana insuficiente para arrancar los agentes.",
    )


def test_el_body_no_elige_la_identidad(fabrica, firmar) -> None:
    vistos: list[dict[str, Any]] = []

    def invocar(pregunta: str, config: dict[str, Any]) -> dict[str, Any]:
        vistos.append(config)
        return {"respuesta": pregunta, "thread_id": config["configurable"]["thread_id"]}

    credencial = firmar(roles=["analista", "offline_access"])
    with fabrica(invocar=invocar) as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={
                "pregunta": "como va el corte",
                "user_id": "usr-2",
                "roles": ["admin"],
                "area": "otra",
            },
            headers=_cabecera(credencial),
        )
    assert respuesta.status_code == 202
    assert respuesta.json()["estado"] == "en_proceso"
    hilo = respuesta.json()["thread_id"]
    assert hilo.startswith("usr-1:")
    assert not hilo.startswith("usr-2:")
    configurable = vistos[0]["configurable"]
    assert configurable["user_id"] == "usr-1"
    assert configurable["roles"] == ["analista", "offline_access"]
    assert configurable["area"] == "riesgo"
    assert configurable["contexto"]["user_id"] == "usr-1"
    assert configurable["agente"] == "copiloto"


def test_hilo_de_otro_usuario_responde_404(fabrica, firmar) -> None:
    llamados: list[str] = []

    def invocar(pregunta: str, config: dict[str, Any]) -> dict[str, Any]:
        llamados.append(pregunta)
        return {"respuesta": pregunta, "thread_id": config["configurable"]["thread_id"]}

    ajeno = f"usr-2:{uuid4()}:copiloto"
    with fabrica(invocar=invocar) as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola", "thread_id": ajeno},
            headers=_cabecera(firmar()),
        )
    assert respuesta.status_code == 404
    assert llamados == []
    detalle = respuesta.json()["detail"].lower()
    assert "prohib" not in detalle
    assert "403" not in detalle


def test_hilo_propio_se_reutiliza(fabrica, firmar) -> None:
    sesion = uuid4()
    hilo = f"usr-1:{sesion}:copiloto"
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola", "thread_id": hilo},
            headers=_cabecera(firmar()),
        )
    assert respuesta.status_code == 202
    assert respuesta.json()["thread_id"] == hilo


def test_ventana_insuficiente_deja_los_agentes_en_503(fabrica, firmar) -> None:
    credencial = firmar()
    with fabrica(verificar=_ventana_insuficiente) as cliente:
        copiloto = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "hola"},
            headers=_cabecera(credencial),
        )
        aprobacion = cliente.post(
            f"/aprobaciones/{uuid4()}",
            json={"decision": "aprobar"},
            headers=_cabecera(credencial),
        )
        salud = cliente.get("/health")
    assert copiloto.status_code == 503
    assert "insuficiente" in copiloto.json()["detail"]
    assert aprobacion.status_code == 503
    assert salud.status_code == 200
    assert salud.json()["status"] == "ok"


def test_aprobacion_sin_credencial_responde_401(fabrica) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post(
            f"/aprobaciones/{uuid4()}",
            json={"decision": "aprobar"},
        )
    assert respuesta.status_code == 401


def test_aprobacion_desconocida_responde_404(fabrica, firmar) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post(
            f"/aprobaciones/{uuid4()}",
            json={"decision": "aprobar"},
            headers=_cabecera(firmar()),
        )
    assert respuesta.status_code == 404


def _esperar_estado(cliente: Any, hilo: str, credencial: str) -> dict[str, Any]:
    ultima: dict[str, Any] = {}
    for _ in range(50):
        respuesta = cliente.get(
            f"/copiloto/sesiones/{hilo}",
            headers=_cabecera(credencial),
        )
        assert respuesta.status_code == 200
        ultima = respuesta.json()
        if ultima["estado"] != "en_proceso":
            return ultima
        time.sleep(0.02)
    return ultima


def test_pregunta_demasiado_larga_responde_422(fabrica, firmar) -> None:
    with fabrica() as cliente:
        respuesta = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "a" * 2001},
            headers=_cabecera(firmar()),
        )
    assert respuesta.status_code == 422


def test_un_usuario_no_ve_las_sesiones_de_otro(fabrica, firmar) -> None:
    propia = firmar()
    ajena = firmar(sub="usr-2")
    with fabrica() as cliente:
        creada = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "como va el corte"},
            headers=_cabecera(propia),
        )
        hilo = creada.json()["thread_id"]
        mias = cliente.get("/copiloto/sesiones", headers=_cabecera(propia))
        otras = cliente.get("/copiloto/sesiones", headers=_cabecera(ajena))
        detalle = cliente.get(f"/copiloto/sesiones/{hilo}", headers=_cabecera(ajena))
    assert creada.status_code == 202
    assert any(fila["thread_id"] == hilo for fila in mias.json())
    assert otras.json() == []
    assert detalle.status_code == 404


def test_el_auditor_no_lista_el_chat(fabrica, firmar) -> None:
    with fabrica() as cliente:
        respuesta = cliente.get(
            "/copiloto/sesiones",
            headers=_cabecera(firmar(roles=["auditor"])),
        )
    assert respuesta.status_code == 403


def test_la_pausa_deja_aprobacion_y_el_get_trae_el_id(fabrica, firmar) -> None:
    reiniciar_aprobaciones()

    def invocar(pregunta: str, config: dict[str, Any]) -> dict[str, Any]:
        hilo = config["configurable"]["thread_id"]
        return {
            "__interrupt__": [
                _Pausa(
                    {
                        "thread_id": hilo,
                        "agente": "copiloto",
                        "rol_requerido": "analista",
                        "borrador": {"nivel_riesgo": "alto"},
                        "evidencia": [],
                        "motivo": "confianza baja",
                    }
                )
            ],
            "salida": {"nivel_riesgo": "alto", "requiere_revision_humana": True},
        }

    credencial = firmar()
    with fabrica(invocar=invocar) as cliente:
        creada = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "que segmento recorto"},
            headers=_cabecera(credencial),
        )
        hilo = creada.json()["thread_id"]
        estado = _esperar_estado(cliente, hilo, credencial)
    assert creada.status_code == 202
    assert estado["estado"] == "esperando_aprobacion"
    assert estado["aprobacion_id"]
    assert any(fila["id"] == estado["aprobacion_id"] for fila in listar())


class _Pausa:
    def __init__(self, value: dict[str, Any]) -> None:
        self.value = value


_LLAMADA = {
    "id": "call-1",
    "herramienta": "cubo_consultar",
    "argumentos": {"corte": 202609, "cuenta": "999"},
    "resultado": '{"llamada_id": "ll-abc1234567", "cuenta": "999", "cifra": "0.1"}',
}


def _invocar_con_llamada(pregunta: str, config: dict[str, Any]) -> dict[str, Any]:
    return {"salida": {"nivel_riesgo": "bajo"}, "llamadas": [_LLAMADA]}


def test_la_llamada_propia_se_lee_enmascarada_y_no_sale_en_el_hilo(fabrica, firmar) -> None:
    credencial = firmar()
    with fabrica(invocar=_invocar_con_llamada) as cliente:
        creada = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "como va el corte"},
            headers=_cabecera(credencial),
        )
        hilo = creada.json()["thread_id"]
        estado = _esperar_estado(cliente, hilo, credencial)
        por_id = cliente.get(
            f"/copiloto/sesiones/{hilo}/llamadas/call-1",
            headers=_cabecera(credencial),
        )
        por_cita = cliente.get(
            f"/copiloto/sesiones/{hilo}/llamadas/ll-abc1234567",
            headers=_cabecera(credencial),
        )
    assert creada.status_code == 202
    assert "llamadas" not in estado
    assert por_id.status_code == 200
    cuerpo = por_id.json()
    assert cuerpo["herramienta"] == "cubo_consultar"
    assert "***" in cuerpo["argumentos_resumidos"]
    assert "999" not in cuerpo["argumentos_resumidos"]
    assert "***" in cuerpo["resultado"]
    assert "999" not in cuerpo["resultado"]
    assert por_cita.json() == cuerpo


def test_llamada_ajena_o_inexistente_responde_404(fabrica, firmar) -> None:
    propia = firmar()
    ajena = firmar(sub="usr-2")
    with fabrica(invocar=_invocar_con_llamada) as cliente:
        creada = cliente.post(
            "/copiloto/preguntar",
            json={"pregunta": "como va el corte"},
            headers=_cabecera(propia),
        )
        hilo = creada.json()["thread_id"]
        _esperar_estado(cliente, hilo, propia)
        de_otro = cliente.get(
            f"/copiloto/sesiones/{hilo}/llamadas/call-1",
            headers=_cabecera(ajena),
        )
        desconocida = cliente.get(
            f"/copiloto/sesiones/{hilo}/llamadas/call-no",
            headers=_cabecera(propia),
        )
    assert de_otro.status_code == 404
    assert desconocida.status_code == 404
    assert "prohib" not in de_otro.json()["detail"].lower()


def test_olvidar_preferencias_borra_solo_las_propias(fabrica, firmar) -> None:
    from langgraph.store.memory import InMemoryStore

    from basecards.plataforma.memoria import namespace_preferencias

    credencial = firmar()
    with fabrica() as cliente:
        assert cliente.app.state.copiloto_store is None
        vacio = cliente.delete("/copiloto/preferencias", headers=_cabecera(credencial))
    assert vacio.status_code == 204

    store = InMemoryStore()
    store.put(namespace_preferencias("usr-1"), "tono", {"nivel": "alto"})
    store.put(namespace_preferencias("usr-2"), "tono", {"nivel": "bajo"})
    with fabrica() as cliente:
        cliente.app.state.copiloto_store = store
        respuesta = cliente.delete("/copiloto/preferencias", headers=_cabecera(credencial))
    assert respuesta.status_code == 204
    assert respuesta.content == b""
    assert store.get(namespace_preferencias("usr-1"), "tono") is None
    item = store.get(namespace_preferencias("usr-2"), "tono")
    assert item is not None
    assert item.value["nivel"] == "bajo"


def test_el_auditor_no_lee_llamadas_ni_borra_preferencias(fabrica, firmar) -> None:
    credencial = firmar(roles=["auditor"])
    with fabrica() as cliente:
        lectura = cliente.get(
            "/copiloto/sesiones/usr-1:00000000-0000-0000-0000-000000000001:copiloto/llamadas/call-1",
            headers=_cabecera(credencial),
        )
        olvido = cliente.delete("/copiloto/preferencias", headers=_cabecera(credencial))
    assert lectura.status_code == 403
    assert olvido.status_code == 403


def test_score_cohorte_exige_jwt_y_sin_mpdc_responde_503(fabrica, firmar) -> None:
    """Las rutas del MPDC exigen el JWT; sin ``cargar_mpdc`` no hay modelo y responden 503."""
    with fabrica() as cliente:
        assert cliente.post("/score-cohorte").status_code == 401
        assert cliente.get("/modelo", headers=_cabecera(firmar())).status_code == 503
        assert cliente.get("/salud").status_code == 503
