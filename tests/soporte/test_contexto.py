from __future__ import annotations

from basecards.soporte.contexto import incidentes_buscar_similares, precargar_contexto
from basecards.soporte.hallazgos import Hallazgo


def test_precargar_contexto_k01():
    h = Hallazgo(
        regla_id="K-01",
        severidad="alta",
        descripcion="Cohorte DARIA fuera de intervalo NCL",
        filas_afectadas=3,
        total_filas=100,
        pct_filas=3.0,
        detalle={"hallazgo_id": "K-01-test", "cohorte": {"STRATEGY": "DARIA 1.6"}},
    )
    ctx = precargar_contexto(h)
    assert ctx.regla["regla_id"] == "K-01"
    assert ctx.regla["categoria_sugerida"] == "deterioro_riesgo"
    assert ctx.incidentes_similares
    assert ctx.similitud_max >= 0.7
    assert any(i["incidente_id"] == "INC-003" for i in ctx.incidentes_similares)


def test_incidentes_r14():
    h = Hallazgo(
        regla_id="R-14",
        severidad="critica",
        descripcion="NCL no cuadra con GCL recuperacion",
        filas_afectadas=1,
        total_filas=10,
        pct_filas=10.0,
        detalle={"hallazgo_id": "R-14-x"},
    )
    sims = incidentes_buscar_similares(h, k=3)
    assert sims
    assert sims[0]["regla_id"] == "R-14"


def test_precargar_incluye_docs():
    h = Hallazgo(
        regla_id="K-01",
        severidad="media",
        descripcion="desviacion prediccion cohorte intervalo",
        filas_afectadas=1,
        total_filas=1,
        pct_filas=100.0,
        detalle={"hallazgo_id": "K-01-docs"},
    )
    ctx = precargar_contexto(h)
    # Manual/PRD deberían matchear keywords
    assert isinstance(ctx.docs, list)
