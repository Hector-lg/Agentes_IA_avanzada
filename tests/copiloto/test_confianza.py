"""Confianza del Copiloto: la fórmula no publica el número del modelo."""

from __future__ import annotations

import json

from basecards.copiloto.confianza import calcular_confianza, requiere_revision_humana

MARCADOR = "{{m.tasa_ncl.202401.MOB12|pct2}}"


def _llamada(herramienta: str = "cubo_metricas_cohorte") -> dict:
    return {
        "id": "c1",
        "herramienta": herramienta,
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


def _evidencia(**cambios: object) -> dict:
    item = {
        "herramienta": "cubo_metricas_cohorte",
        "cifra": MARCADOR,
        "llamada_id": "c1",
    }
    item.update(cambios)
    return item


def test_evidencia_completa_da_07_y_no_usa_la_del_modelo() -> None:
    resultado = calcular_confianza(
        [_evidencia()],
        [_llamada()],
        memo=f"En MOB 12 la tasa es {MARCADOR}.",
        rentabilidad=MARCADOR,
        confianza_llm=0.99,
    )

    assert resultado.confianza == 0.7
    assert resultado.confianza != resultado.confianza_llm
    assert resultado.similitud == 0.0
    assert resultado.evidencia_cuantitativa == 1.0
    assert resultado.consistencia == 1.0
    assert resultado.requiere_revision_humana is False
    assert resultado.motivos == ()


def test_nombre_de_herramienta_distinto_baja_de_06() -> None:
    resultado = calcular_confianza(
        [_evidencia(herramienta="otra", cifra="sin marcador")],
        [_llamada()],
        memo="La cosecha se observa estable.",
        rentabilidad="sin cifra",
        confianza_llm=0.99,
    )

    assert resultado.confianza == 0.55
    assert resultado.confianza < 0.6
    assert resultado.consistencia == 0.5
    assert resultado.requiere_revision_humana is True
    assert "confianza_bajo_umbral" in resultado.motivos
    assert "evidencia_invalida" not in resultado.motivos


def test_el_modelo_pide_revision_aunque_la_confianza_alcance() -> None:
    resultado = calcular_confianza(
        [_evidencia(cifra="sin marcador")],
        [_llamada()],
        memo="La cosecha se observa estable.",
        llm_pide_revision=True,
        confianza_llm=0.2,
    )

    assert resultado.confianza == 0.7
    assert resultado.requiere_revision_humana is True
    assert resultado.motivos == ("llm_pide_revision",)


def test_pasos_agotados_piden_revision() -> None:
    resultado = calcular_confianza(
        [_evidencia(cifra="sin marcador")],
        [_llamada()],
        memo="La cosecha se observa estable.",
        pasos_usados=8,
        max_pasos=8,
    )

    assert resultado.requiere_revision_humana is True
    assert "pasos_agotados" in resultado.motivos


def test_esquema_invalido_pide_revision() -> None:
    resultado = calcular_confianza(
        [_evidencia(cifra="sin marcador")],
        [_llamada()],
        memo="La cosecha se observa estable.",
        esquema_invalido=True,
    )

    assert resultado.requiere_revision_humana is True
    assert "esquema_invalido" in resultado.motivos


def test_llamada_inexistente_pide_revision() -> None:
    resultado = calcular_confianza(
        [_evidencia(llamada_id="no-existe")],
        [_llamada()],
        memo="La cosecha se observa estable.",
        confianza_llm=0.99,
    )

    assert resultado.requiere_revision_humana is True
    assert "evidencia_invalida" in resultado.motivos
    assert resultado.confianza != 0.99


def test_sin_evidencia_la_cuantitativa_es_cero() -> None:
    resultado = calcular_confianza([], [_llamada()], memo="No hay una cifra que citar.")

    assert resultado.evidencia_cuantitativa == 0.0
    assert resultado.consistencia == 0.0
    assert resultado.confianza == 0.0
    assert resultado.requiere_revision_humana is True


def test_requiere_revision_humana_es_el_or_de_las_cinco_causas() -> None:
    assert requiere_revision_humana(confianza=0.7) is False
    assert requiere_revision_humana(confianza=0.59) is True
    assert requiere_revision_humana(confianza=0.9, llm_pide_revision=True) is True
    assert requiere_revision_humana(confianza=0.9, pasos_agotados=True) is True
    assert requiere_revision_humana(confianza=0.9, esquema_invalido=True) is True
    assert requiere_revision_humana(confianza=0.9, evidencia_invalida=True) is True
