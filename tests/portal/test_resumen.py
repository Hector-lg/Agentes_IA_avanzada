"""Resumen del corte para el inicio: dictamen, pipeline, pendientes y actividad."""

from __future__ import annotations

import hashlib

import pytest

from basecards.portal import resumen
from basecards.soporte.hallazgos import Hallazgo
from basecards.soporte.tickets import BandejaTickets
from tests.portal.conftest import CORTE, escribir, publicar_e1, publicar_e2


def test_duracion():
    assert resumen.duracion(85.82) == "1 min 26 s"
    assert resumen.duracion(41) == "41 s"
    assert resumen.duracion(None) == ""


def test_reglas_de_e1_son_las_de_la_politica_menos_k01():
    assert resumen.reglas_e1() == 29


def test_corte_publicado(dirs):
    publicar_e1(dirs)
    publicar_e2(dirs)
    r = resumen.resumen(CORTE, **dirs)
    assert r.dictamen == "apto"
    assert r.reglas_con_hallazgos == ["C-02", "P-03", "R-10"]  # N-01 solo informa
    assert r.k01, "las predicciones del mock tienen desviaciones para K-01"
    graves_k01 = sum(h["severidad"] in ("critica", "alta") for h in r.k01)
    assert r.graves == 1 + graves_k01  # R-10 y lo grave de K-01
    assert not r.sintetico
    assert r.etapas[2].cifras["Hallazgos K-01"] == str(len(r.k01))  # K-01 corrió una sola vez

    pasos = resumen.pipeline(r)
    assert [p.etapa for p in pasos] == ["E1", "E2", "E3", "E4", "E7"]
    assert [p.estado for p in pasos] == [
        "completo",
        "completo",
        "completo",
        "pendiente",
        "esperando",
    ]
    assert pasos[0].nota == "1,234 filas"
    assert pasos[1].nota == "MPDC v1 (champion)"
    assert pasos[4].nota == f"{r.graves} hallazgos críticos o altos por revisar"


def test_corte_sin_publicar(dirs):
    r = resumen.resumen(CORTE, **dirs)
    assert r.dictamen is None and r.k01 == [] and r.graves == 0
    assert {p.estado for p in resumen.pipeline(r)} == {"pendiente"}
    avisos = resumen.avisos(r)
    assert [a.nivel for a in avisos] == ["pendiente"] * 3
    assert avisos[0].detalle.startswith("python -m basecards.ingesta")
    assert resumen.actividad(r) == []


def test_pendientes_del_mas_grave_al_menos(dirs):
    publicar_e1(dirs)  # sin scoring: E2 y E3 piden correr el MPDC
    avisos = resumen.avisos(resumen.resumen(CORTE, **dirs))
    assert [a.nivel for a in avisos] == ["pendiente", "pendiente", "alta"]
    assert avisos[0].titulo == f"E2 · El corte {CORTE} no se ha puntuado."
    assert avisos[0].detalle == f"python -m basecards.modelo.puntuar --corte {CORTE}"
    assert avisos[2].titulo == "R-10 · STRATEGY_SEGMENT fuera del catálogo de su familia"
    assert avisos[2].detalle == "600 filas (48.6%) · $2.5 M involucrados"


def test_actividad_con_huellas(dirs):
    publicar_e1(dirs)
    publicar_e2(dirs)
    escribir(dirs["dir_modelos"] / "champion.json", {"version": 1, "fecha": "2026-11-28T00:51:22"})
    r = resumen.resumen(CORTE, **dirs)
    eventos = resumen.actividad(r)
    assert [e.que for e in eventos] == [
        f"MPDC v1 publicó {r.evento['resumen']['filas_predicciones']:,} predicciones",
        "MPDC v1 quedó como champion",
        "Validación E1: dictamen apto, 4 hallazgos",
        "Ingesta guardó base_cards.csv (1,234 filas)",
    ]
    validacion = (dirs["dir_cortes"] / str(CORTE) / "hallazgos_e1.json").read_bytes()
    assert eventos[2].huella == hashlib.sha256(validacion).hexdigest()


@pytest.mark.parametrize("archivo", ["base_cards_sintetica.csv", "Base_Cards_SINTETICA_v2.csv"])
def test_datos_sinteticos(dirs, archivo):
    publicar_e1(dirs)
    ruta = dirs["dir_cortes"] / str(CORTE) / "manifest.json"
    escribir(
        ruta, {"creado": "2026-11-26T23:37:41+00:00", "filas": 1, "fuente": {"archivo": archivo}}
    )
    assert resumen.resumen(CORTE, **dirs).sintetico


def test_publicado_e1(dirs):
    assert resumen.publicado_e1(CORTE, dirs["dir_cortes"]) == (None, None)
    publicar_e1(dirs, dictamen=None)
    manifiesto, validacion = resumen.publicado_e1(CORTE, dirs["dir_cortes"])
    assert manifiesto["filas"] == 1234 and validacion is None


def test_alerta_e1_con_hallazgos_graves(dirs, monkeypatch):
    monkeypatch.delenv("FECHA_CORTE", raising=False)
    assert not resumen.alerta_e1(dir_cortes=dirs["dir_cortes"])  # sin cortes
    publicar_e1(dirs)  # trae R-10, de severidad alta
    assert resumen.alerta_e1(dir_cortes=dirs["dir_cortes"])  # el corte más reciente
    assert resumen.alerta_e1(CORTE, dirs["dir_cortes"])
    publicar_e1(dirs, corte=202610, dictamen=None)  # sin validación, no hay alerta
    assert not resumen.alerta_e1(202610, dirs["dir_cortes"])


def test_aprobaciones_de_e7_en_el_pipeline_y_los_pendientes(dirs):
    publicar_e1(dirs)  # R-10 alta; sin scoring
    r = resumen.resumen(CORTE, **dirs)
    revision = resumen.pipeline(r, aprobaciones=2)[-1]
    assert revision.estado == "esperando"
    assert revision.nota == "2 aprobaciones pendientes · 1 hallazgos críticos o altos por revisar"
    assert resumen.pipeline(r, aprobaciones=1)[-1].nota.startswith("1 aprobación pendiente")
    extra = [resumen.Aviso("aprobar", "Copiloto · Riesgo alto", "Pide ana")]
    niveles = [a.nivel for a in resumen.avisos(r, extra=extra)]
    assert niveles == ["pendiente", "pendiente", "aprobar", "alta"]  # después de lo crítico


def ticket(caja, regla: str, prioridad: str, confianza: float, revision: bool = False):
    hallazgo = Hallazgo(
        regla_id=regla,
        severidad=prioridad,
        descripcion="Cohorte fuera del intervalo [0.13983146360913093, 0.385] en tasa_ncl",
        filas_afectadas=2,
        total_filas=10,
        pct_filas=20.0,
        detalle={
            "corte": CORTE,
            "prioridad": {"prioridad": prioridad},
            "confianza": {"confianza": confianza, "requiere_revision_humana": revision},
        },
    )
    return caja.ticket_crear(hallazgo, corte=CORTE)


def test_tickets_de_e4_en_el_resumen(dirs, monkeypatch):
    bandeja = dirs["dir_cortes"].parent / "bandeja.sqlite3"
    monkeypatch.setenv("BANDEJA_TICKETS", str(bandeja))
    publicar_e1(dirs)
    publicar_e2(dirs)
    assert resumen.resumen(CORTE, **dirs).tickets == []
    assert not bandeja.exists()  # leer no crea la bandeja
    caja = BandejaTickets(ruta=bandeja)
    critico = ticket(caja, "K-01", "critica", 0.91, revision=True)
    ticket(caja, "K-01", "media", 0.5)
    cerrado = ticket(caja, "K-01", "alta", 0.7)
    caja.ticket_actualizar_campos(cerrado.ticket_id, estado="cerrado")
    caja.cerrar()

    r = resumen.resumen(CORTE, **dirs)
    assert len(r.tickets) == 3 and len(r.tickets_abiertos) == 2
    assert resumen.pipeline(r)[3].nota == "3 tickets en la bandeja"
    avisos = resumen.avisos(r)
    assert avisos[0] == resumen.Aviso(
        "critica",
        f"{critico.ticket_id} · K-01: Cohorte fuera del intervalo [0.140, 0.385] en tasa_ncl",
        "En revisión manual · diagnóstico con confianza 0.91",
    )
    assert not any(a.titulo.startswith("K-01 · ") for a in avisos)  # los K-01 ya son tickets
    assert r.dictamen == "apto" and r.dictamen_final == "apto" and r.dictamen_e4 is None

    caja = BandejaTickets(ruta=bandeja)
    caja.corte_dictaminar(CORTE, "no_apto", motivo="política por K-01")
    caja.cerrar()
    r = resumen.resumen(CORTE, **dirs)
    assert r.dictamen == "apto"  # el de E1 no cambia
    assert r.dictamen_final == "no apto"  # pero manda el de la política de E4
    evento = resumen.actividad(r)[0]
    assert evento.que == "El Agente de Soporte dictaminó el corte: no apto (política por K-01)"
