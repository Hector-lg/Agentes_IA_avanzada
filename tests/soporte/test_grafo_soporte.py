from __future__ import annotations

from basecards.soporte.grafo import correr_soporte
from basecards.soporte.predicciones.mock import generar_predicciones_mock
from basecards.soporte.sintetico import generar_cubo_sintetico
from basecards.soporte.tickets import BandejaTickets


def test_grafo_soporte_e2e_sin_llm():
    cubo = generar_cubo_sintetico(mobs_por_cohorte=2)
    pred = generar_predicciones_mock(cubo, forzar_fuera=True)
    bandeja = BandejaTickets(memoria=True)
    final = correr_soporte(
        cubo,
        fecha_corte=202609,
        predicciones=pred,
        usar_llm=False,
        bandeja=bandeja,
    )
    assert final.get("dictamen_e1") in {"apto", "no apto"}
    assert final.get("tickets")
    assert any(t["regla_id"] == "K-01" for t in final["tickets"])
    # Diagnóstico presente (determinista)
    assert any(
        (h.get("detalle") or {}).get("diagnostico") for h in (final.get("hallazgos") or [])
    )


def test_grafo_esquema_no_apto_sin_llm():
    cubo = generar_cubo_sintetico(mobs_por_cohorte=1).drop(columns=["REVENUE"])
    bandeja = BandejaTickets(memoria=True)
    final = correr_soporte(cubo, usar_llm=False, bandeja=bandeja)
    assert final.get("dictamen_e1") == "no apto"
    assert final.get("dictamen_final") in {"no_apto", "apto"}
    assert any(t["regla_id"] == "R-01" for t in final.get("tickets") or [])
