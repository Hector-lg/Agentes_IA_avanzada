from __future__ import annotations

from basecards.soporte.consolidar import consolidar_hallazgos
from basecards.soporte.enriquecer import enriquecer_hallazgo
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.politica import aplicar_politica
from basecards.soporte.predicciones.mock import generar_predicciones_mock
from basecards.soporte.reglas.k_reglas import evaluar_k01


def test_politica_critica_escala_y_no_apto():
    d = aplicar_politica(prioridad="critica", confianza=0.9)
    assert "corte_dictaminar:no_apto" in d.acciones
    assert d.marcar_no_apto
    assert d.notificar_lider_riesgo


def test_politica_confianza_baja_solo_revision():
    d = aplicar_politica(prioridad="critica", confianza=0.2)
    assert d.revision_manual
    assert "marcar_revision_manual" in d.acciones
    assert not d.marcar_no_apto


def test_enriquecer_hallazgo_k01_completo():
    pred = generar_predicciones_mock(forzar_fuera=True)
    k01 = consolidar_hallazgos(evaluar_k01(pred), corte=202609)
    assert k01
    enr = enriquecer_hallazgo(k01[0], fecha_corte=202609)
    assert "prioridad" in enr.detalle
    assert "confianza" in enr.detalle
    assert "politica" in enr.detalle
    assert "diagnostico" in enr.detalle
    assert enr.detalle["diagnostico"]["categoria_causa"] == "deterioro_riesgo"
    assert enr.detalle["diagnostico"]["pendiente_de_diagnostico"] is True


def test_enriquecer_r14():
    h = Hallazgo(
        regla_id="R-14",
        severidad="critica",
        descripcion="NCL roto",
        filas_afectadas=50,
        total_filas=1000,
        pct_filas=5.0,
        monto_involucrado=20_000,
        detalle={"hallazgo_id": "R-14-202609-x"},
    )
    enr = enriquecer_hallazgo(h)
    assert enr.detalle["prioridad"]["prioridad"] == "critica"
    assert enr.detalle["diagnostico"]["categoria_causa"] == "regla_contable"
