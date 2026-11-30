from __future__ import annotations

from basecards.soporte.confianza import calcular_confianza, evidencia_cuantitativa
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.prioridad import calcular_prioridad


def _h(
    regla: str = "R-14",
    sev: str = "critica",
    filas: int = 10,
    monto: float = 0.0,
    **detalle,
) -> Hallazgo:
    return Hallazgo(
        regla_id=regla,
        severidad=sev,
        descripcion="test",
        filas_afectadas=filas,
        total_filas=100,
        pct_filas=10.0,
        monto_involucrado=monto,
        detalle=detalle,
    )


def test_prioridad_regla_critica_es_critica():
    res = calcular_prioridad(_h(sev="critica", filas=1))
    assert res.prioridad == "critica"
    assert res.puntaje > 0


def test_prioridad_sube_con_filas_y_monto():
    baja = calcular_prioridad(_h(sev="baja", filas=1, monto=0))
    alta = calcular_prioridad(_h(sev="baja", filas=10_000, monto=1_000_000))
    assert alta.puntaje > baja.puntaje


def test_evidencia_determinista_es_1():
    assert evidencia_cuantitativa(_h("R-05", "alta")) == 1.0


def test_evidencia_k01_usa_desviacion():
    h = _h("K-01", "alta", desviacion=2.5)
    assert evidencia_cuantitativa(h) == 1.0
    h2 = _h("K-01", "media", desviacion=1.25)
    assert evidencia_cuantitativa(h2) == 0.5


def test_confianza_baja_pide_revision():
    # similitud 0 y consistencia baja → confianza < 0.6
    conf = calcular_confianza(_h(), similitud_max_incidente=0.0, consistencia=0.0)
    assert conf.confianza < 0.6
    assert conf.requiere_revision_humana
    assert "confianza_bajo_umbral" in conf.motivos_revision


def test_confianza_alta_sin_revision():
    conf = calcular_confianza(_h(), similitud_max_incidente=1.0, consistencia=1.0)
    assert conf.confianza >= 0.6
    assert not conf.requiere_revision_humana
