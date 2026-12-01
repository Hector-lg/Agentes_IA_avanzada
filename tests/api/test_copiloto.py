"""Rutas del Copiloto (issue 08) y la reanudación de aprobaciones (issue 13).

La identidad sale del JWT. Un hilo de otro usuario responde 404.
Una aprobación desconocida responde 404; el detalle de la cola está en
``tests/api/test_aprobaciones.py``.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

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
    assert respuesta.status_code == 200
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
    assert respuesta.status_code == 200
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


def test_score_cohorte_exige_jwt_y_sin_mpdc_responde_503(fabrica, firmar) -> None:
    """Las rutas del MPDC exigen el JWT; sin ``cargar_mpdc`` no hay modelo y responden 503."""
    with fabrica() as cliente:
        assert cliente.post("/score-cohorte").status_code == 401
        assert cliente.get("/modelo", headers=_cabecera(firmar())).status_code == 503
        assert cliente.get("/salud").status_code == 503
