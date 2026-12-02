"""Cierre en código: evidencia real, marcadores y la confianza del modelo aparte."""

from __future__ import annotations

import json

from basecards.copiloto.estado import estado_inicial_copiloto
from basecards.copiloto.nodos.cierre import nodo_cierre

MARCADOR = "{{m.tasa_ncl.202401.MOB12|pct2}}"


def _llamada() -> dict:
    return {
        "id": "c1",
        "herramienta": "cubo_metricas_cohorte",
        "argumentos": {"llave": {"VINTAGE": 202401}},
        "resultado": json.dumps(
            {
                "llamada_id": "ll-abc1234567",
                "llave": {"VINTAGE": 202401},
                "columnas": ["MOB", "cohortes", "cuentas", "tasa_ncl"],
                "por_mob": [[12, 1, 100, 0.0234]],
            }
        ),
    }


def _salida(**cambios: object) -> dict:
    datos: dict[str, object] = {
        "nivel_riesgo": "alto",
        "rentabilidad_esperada": MARCADOR,
        "confianza": 0.82,
        "evidencia": [
            {
                "herramienta": "cubo_metricas_cohorte",
                "cifra": MARCADOR,
                "llamada_id": "c1",
            }
        ],
        "drivers": [{"feature": "SCORE_ORD", "contribucion": 0.0031}],
        "accion_sugerida": "monitorear",
        "borrador_memo": f"En MOB 12 la tasa es {MARCADOR}.",
        "requiere_revision_humana": False,
    }
    datos.update(cambios)
    return datos


def _estado(salida: dict, **extra: object) -> dict:
    estado = estado_inicial_copiloto("¿Cómo va la tasa NCL de 202401?", "run-11")
    estado["llamadas"] = [_llamada()]
    estado["salida"] = salida
    estado.update(extra)
    return estado


def test_llamada_inexistente_rechaza_y_no_sustituye() -> None:
    salida = _salida(
        evidencia=[
            {"herramienta": "cubo_metricas_cohorte", "cifra": MARCADOR, "llamada_id": "no-existe"}
        ]
    )

    resultado = nodo_cierre()(_estado(salida))

    assert resultado["requiere_revision_humana"] is True
    assert resultado["salida"]["requiere_revision_humana"] is True
    assert "evidencia_invalida" in resultado["motivo_cierre"]
    assert MARCADOR in resultado["salida"]["borrador_memo"]
    assert resultado["salida"]["confianza"] != 0.82
    assert resultado["confianza_llm"] == 0.82


def test_confianza_bajo_06_pide_revision_humana() -> None:
    salida = _salida(
        rentabilidad_esperada="sin cifra",
        borrador_memo="La cosecha se observa estable.",
        evidencia=[
            {"herramienta": "otra", "cifra": "sin marcador", "llamada_id": "c1"},
        ],
    )

    resultado = nodo_cierre()(_estado(salida))

    assert resultado["salida"]["confianza"] == 0.55
    assert resultado["salida"]["confianza"] != resultado["confianza_llm"]
    assert resultado["requiere_revision_humana"] is True
    assert "confianza_bajo_umbral" in resultado["motivo_cierre"]
    assert "evidencia_invalida" not in resultado["motivo_cierre"]


def test_marcadores_se_sustituyen_con_la_cifra_de_la_llamada() -> None:
    resultado = nodo_cierre()(_estado(_salida()))
    memo = resultado["salida"]["borrador_memo"]

    assert "2.34%" in memo
    assert MARCADOR not in memo
    assert resultado["salida"]["rentabilidad_esperada"] == "2.34%"
    assert resultado["salida"]["evidencia"][0]["cifra"] == "2.34%"
    assert resultado["salida"]["confianza"] == 0.7
    assert resultado["confianza_llm"] == 0.82
    assert resultado["requiere_revision_humana"] is False
    assert resultado["motivo_cierre"] == "ok"


def test_exploracion_no_hereda_la_revision_del_analisis() -> None:
    estado = _estado(
        {
            "tipo": "exploracion_cubo",
            "respuesta_texto": "Hay 12 cosechas en el corte.",
            "datos_resumen": {"cosechas": 12},
            "requiere_revision_humana": True,
        },
        requiere_revision_humana=True,
        triage={"tipo": "exploracion_cubo", "cohortes": [], "filtros": {}},
    )

    resultado = nodo_cierre()(estado)

    assert resultado["requiere_revision_humana"] is False
    assert resultado["motivo_cierre"] == "ok"
    assert resultado["salida"]["respuesta_texto"] == "Hay 12 cosechas en el corte."
    assert resultado["salida"]["datos_resumen"] == {"cosechas": 12}
    assert "confianza" not in resultado["salida"]
    assert "requiere_revision_humana" not in resultado["salida"]
    assert "nivel_riesgo" not in resultado["salida"]


def test_numero_literal_en_el_memo_no_es_un_cierre_limpio() -> None:
    salida = _salida(
        rentabilidad_esperada="sin cifra",
        borrador_memo="La tasa observada es 2.34%.",
        evidencia=[
            {"herramienta": "cubo_metricas_cohorte", "cifra": "sin marcador", "llamada_id": "c1"}
        ],
    )

    resultado = nodo_cierre()(_estado(salida))

    assert resultado["requiere_revision_humana"] is True
    assert "memo_invalido" in resultado["motivo_cierre"]
    assert resultado["motivo_cierre"] != "ok"
    assert resultado["salida"]["confianza"] != 0.82
    assert resultado["salida"]["borrador_memo"] == "La tasa observada es 2.34%."
