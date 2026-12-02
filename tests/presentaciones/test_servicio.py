"""Servicio de presentaciones: trabajos, pausas, decisiones y archivos.

Las herramientas son las del grafo de prueba (sin LLM ni cubo). La última
prueba corre las herramientas reales con la redacción de prueba y se omite si
no hay cubo local.
"""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage

from basecards.agentes.presentaciones.grafo import PresentacionesDependencies
from basecards.presentaciones.nodos.redactar import redactar_seccion
from basecards.presentaciones.servicio import (
    Identidad,
    RedactorPlantilla,
    ServicioError,
    ServicioPresentaciones,
)

RAIZ_REPO = Path(__file__).resolve().parents[2]
CUBO = RAIZ_REPO / "data" / "cortes" / "202609" / "base_cards.parquet"

ANA = Identidad("ana", ("analista",), "riesgo")
BETO = Identidad("beto", ("analista",), "riesgo")
LIDER = Identidad("lider1", ("lider_riesgo",), "riesgo")


class EjecutorInmediato:
    """Corre el trabajo en el mismo hilo para que la prueba sea determinista."""

    def submit(self, fn, *args, **kwargs):
        fn(*args, **kwargs)


def _dependencias_falsas(_modo: str) -> PresentacionesDependencies:
    def validar(_ruta):
        return SimpleNamespace(valido=True, version="1.0.0", errores=[], advertencias=[])

    def ensamblar(_skill, salida, **_kwargs):
        Path(salida).parent.mkdir(parents=True, exist_ok=True)
        Path(salida).write_bytes(b"pptx-falso")
        return Path(salida)

    def verificar(archivo, _esperadas, **_kwargs):
        return SimpleNamespace(archivo=Path(archivo), discrepancias=0, detalle=[])

    def graficas(**kwargs):
        if kwargs["grafica_id"] == "fuera_intervalo":
            return {"tabla": {"columnas": ["VINTAGE"], "filas": [[202401]]}}
        return {"categorias": ["202401"], "series": {"Observado": [1.0]}}

    def publicar(origen, destino):
        Path(destino).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origen, destino)
        return destino

    return PresentacionesDependencies(
        skill_validar=validar,
        metricas_calcular=lambda *a, **k: {"{{m.tasa_ncl.202401.MOB12|pct2}}": 0.02},
        graficas_generar=graficas,
        pptx_ensamblar=ensamblar,
        reporte_docx_ensamblar=ensamblar,
        documento_verificar_cifras=verificar,
        documento_convertir=lambda *a, **k: None,
        publicar=publicar,
        llm=RedactorPlantilla(),
    )


@pytest.fixture
def servicio(tmp_path: Path) -> ServicioPresentaciones:
    return ServicioPresentaciones(
        raiz=tmp_path / "artefactos",
        fabrica_dependencias=_dependencias_falsas,
        ejecutor=EjecutorInmediato(),
    )


def _iniciar(servicio: ServicioPresentaciones, quien: Identidad = ANA):
    return servicio.iniciar(
        quien,
        skill="seguimiento-cosechas",
        cohorte="202401",
        corte="202609",
        mob_min=0,
        mob_max=12,
        redaccion="plantilla",
    )


def test_el_trabajo_llega_a_la_aprobacion_del_analista(servicio, tmp_path) -> None:
    trabajo = servicio.obtener(ANA, _iniciar(servicio).id)

    assert trabajo.estado == "aprobacion_publicacion"
    assert trabajo.pendiente["requiere_rol"] == "analista"
    assert trabajo.verificacion["discrepancias"] == 0
    assert servicio.archivo(ANA, trabajo.id, "pptx").name.endswith("_borrador.pptx")
    assert (tmp_path / "artefactos" / "ana" / trabajo.id / "trabajo.json").is_file()


def test_aprobar_publica_y_el_pdf_queda_pendiente_sin_sandbox(servicio) -> None:
    trabajo = _iniciar(servicio)

    servicio.decidir(ANA, trabajo.id, decision="aprobar", comentarios="Conforme")
    final = servicio.obtener(ANA, trabajo.id)

    assert final.estado == "publicado"
    assert servicio.archivo(ANA, trabajo.id, "pptx").name == "seguimiento-cosechas_202609.pptx"
    assert final.ruta_pdf is None
    assert final.decisiones[-1]["comentarios"] == "Conforme"
    with pytest.raises(ServicioError) as exc:
        servicio.archivo(ANA, trabajo.id, "pdf")
    assert exc.value.estado_http == 404


@pytest.mark.parametrize(
    "decision, estado", [("rechazar", "rechazado"), ("solicitar_cambios", "cambios_solicitados")]
)
def test_rechazo_o_ajustes_no_publican(servicio, decision, estado) -> None:
    trabajo = _iniciar(servicio)

    servicio.decidir(ANA, trabajo.id, decision=decision)
    final = servicio.obtener(ANA, trabajo.id)

    assert final.estado == estado
    assert final.ruta_salida is None


def test_otro_usuario_no_ve_ni_decide_el_trabajo(servicio) -> None:
    trabajo = _iniciar(servicio)

    with pytest.raises(ServicioError) as exc:
        servicio.obtener(BETO, trabajo.id)
    assert exc.value.estado_http == 404
    assert servicio.listar(BETO) == []
    assert [t.id for t in servicio.listar(ANA)] == [trabajo.id]


def test_el_lider_de_riesgo_no_aprueba_la_publicacion(servicio) -> None:
    trabajo = _iniciar(servicio)

    with pytest.raises(ServicioError):
        servicio.decidir(LIDER, trabajo.id, decision="aprobar")


def test_sin_rol_analista_no_se_genera(servicio) -> None:
    with pytest.raises(ServicioError) as exc:
        _iniciar(servicio, LIDER)
    assert exc.value.estado_http == 403


def test_validaciones_de_entrada(servicio) -> None:
    with pytest.raises(ServicioError):
        servicio.iniciar(ANA, skill="no-existe", cohorte="202401", corte=None, mob_min=0, mob_max=1)
    with pytest.raises(ServicioError):
        servicio.iniciar(
            ANA, skill="seguimiento-cosechas", cohorte="2024", corte=None, mob_min=0, mob_max=1
        )
    with pytest.raises(ServicioError):
        servicio.obtener(ANA, "../../etc")


def test_decidir_dos_veces_es_conflicto(servicio) -> None:
    trabajo = _iniciar(servicio)
    servicio.decidir(ANA, trabajo.id, decision="rechazar")

    with pytest.raises(ServicioError) as exc:
        servicio.decidir(ANA, trabajo.id, decision="aprobar")
    assert exc.value.estado_http == 409


def test_un_fallo_deja_el_trabajo_en_error(tmp_path) -> None:
    def romper(modo):
        deps = _dependencias_falsas(modo)

        def falla(*_a, **_k):
            raise RuntimeError("plantilla dañada")

        return PresentacionesDependencies(**{**deps.__dict__, "pptx_ensamblar": falla})

    servicio = ServicioPresentaciones(
        raiz=tmp_path, fabrica_dependencias=romper, ejecutor=EjecutorInmediato()
    )
    trabajo = servicio.obtener(ANA, _iniciar(servicio).id)

    assert trabajo.estado == "error"
    assert trabajo.error["origen"] == "ensamblar_pptx"


def test_la_redaccion_de_prueba_cumple_el_contrato() -> None:
    marcadores = {"{{m.tasa_ncl.202401.MOB12|pct2}}": "NCL de la cohorte, 0.02"}
    for forma in ("vinetas", "analisis"):
        texto = redactar_seccion(
            "Resumen", marcadores, llm=RedactorPlantilla(), num_ctx=1024, forma=forma
        )
        assert "{{m.tasa_ncl.202401.MOB12|pct2}}" in texto
    respuesta = RedactorPlantilla().invoke([HumanMessage(content="otra cosa")])
    assert "prueba" in respuesta.content


@pytest.mark.skipif(not CUBO.is_file(), reason="no hay cubo local del corte 202609")
def test_herramientas_reales_con_redaccion_de_prueba(tmp_path) -> None:
    servicio = ServicioPresentaciones(raiz=tmp_path, ejecutor=EjecutorInmediato())
    trabajo = servicio.obtener(ANA, _iniciar(servicio).id)

    assert trabajo.estado == "aprobacion_publicacion", trabajo.error
    assert trabajo.verificacion["discrepancias"] == 0
    assert servicio.archivo(ANA, trabajo.id, "pptx").stat().st_size > 10_000


# ---------------------------------------------------------------------------
# Aprobación de skill (lider_riesgo) y vencimiento
# ---------------------------------------------------------------------------


@pytest.fixture
def con_skill(tmp_path: Path) -> ServicioPresentaciones:
    from tests.presentaciones.test_proponer_skill import Herramientas

    herramientas = Herramientas(tmp_path / "herramientas")
    return ServicioPresentaciones(
        raiz=tmp_path / "artefactos",
        fabrica_dependencias=lambda _modo: herramientas.dependencias(),
        ejecutor=EjecutorInmediato(),
    )


def test_skill_nueva_la_aprueba_el_lider_y_publica_el_analista(con_skill) -> None:
    trabajo = _iniciar(con_skill)
    assert con_skill.obtener(ANA, trabajo.id).estado == "aprobacion_skill"

    with pytest.raises(ServicioError) as propia:
        con_skill.decidir(ANA, trabajo.id, decision="aprobar")
    assert propia.value.estado_http == 403
    assert [t.id for t in con_skill.listar(LIDER)] == [trabajo.id]
    assert con_skill.obtener(LIDER, trabajo.id).pendiente["requiere_rol"] == "lider_riesgo"

    con_skill.decidir(LIDER, trabajo.id, decision="aprobar", comentarios="Ok")
    intermedio = con_skill.obtener(ANA, trabajo.id)
    assert intermedio.estado == "aprobacion_publicacion"
    assert intermedio.promocion["version"] == "1.1.0"
    # Ya no espera al líder: deja de verlo.
    with pytest.raises(ServicioError):
        con_skill.obtener(LIDER, trabajo.id)

    con_skill.decidir(ANA, trabajo.id, decision="aprobar")
    final = con_skill.obtener(ANA, trabajo.id)
    assert final.estado == "publicado"
    assert [d["tipo"] for d in final.decisiones] == ["aprobacion_skill", "aprobacion_publicacion"]


def test_solicitar_cambios_a_la_skill(con_skill) -> None:
    trabajo = _iniciar(con_skill)
    con_skill.decidir(LIDER, trabajo.id, decision="solicitar_cambios")

    assert con_skill.obtener(ANA, trabajo.id).estado == "cambios_solicitados"


def test_aprobacion_sin_respuesta_vence(con_skill) -> None:
    from datetime import UTC, datetime

    trabajo = _iniciar(con_skill)
    assert con_skill.vencer_pendientes(datetime(2026, 12, 2, tzinfo=UTC)) == []

    vencidos = con_skill.vencer_pendientes(datetime(2026, 12, 5, tzinfo=UTC))

    final = con_skill.obtener(ANA, trabajo.id)
    assert vencidos == [trabajo.id]
    assert final.estado == "rechazado"
    assert final.decisiones[-1]["decision"] == "vencida"
    assert final.decisiones[-1]["aprobador_id"] == "svc-agente-presentaciones"


def test_el_trabajo_guarda_la_etapa_para_la_barra_de_progreso(servicio) -> None:
    trabajo = servicio.obtener(ANA, _iniciar(servicio).id)

    assert trabajo.paso == "Preparando la revisión"
    assert 0.5 < trabajo.avance < 1


def test_skill_de_reporte_word_genera_un_docx(servicio) -> None:
    trabajo = servicio.iniciar(
        ANA,
        skill="reporte-cosechas",
        cohorte="202401",
        corte="202609",
        mob_min=0,
        mob_max=6,
        redaccion="plantilla",
    )
    detalle = servicio.obtener(ANA, trabajo.id)

    assert detalle.ruta_pptx.endswith("_borrador.docx")
    assert servicio.archivo(ANA, trabajo.id, "documento").suffix == ".docx"


@pytest.mark.skipif(not CUBO.is_file(), reason="no hay cubo local del corte 202609")
def test_reporte_word_real_llega_a_la_aprobacion_sin_discrepancias(tmp_path) -> None:
    servicio = ServicioPresentaciones(raiz=tmp_path, ejecutor=EjecutorInmediato())
    trabajo = servicio.iniciar(
        ANA,
        skill="reporte-cosechas",
        cohorte="202401",
        corte="202609",
        mob_min=0,
        mob_max=6,
        redaccion="plantilla",
    )
    detalle = servicio.obtener(ANA, trabajo.id)

    assert detalle.estado == "aprobacion_publicacion", detalle.error
    assert detalle.verificacion["discrepancias"] == 0
    assert servicio.archivo(ANA, trabajo.id, "pptx").suffix == ".docx"


def test_pedir_skill_nueva_pasa_por_el_lider_y_luego_por_el_analista(tmp_path) -> None:
    from tests.presentaciones.test_proponer_skill import Herramientas

    catalogo = tmp_path / "skills"
    shutil.copytree(
        RAIZ_REPO / "skills" / "aprobadas" / "seguimiento-cosechas",
        catalogo / "aprobadas" / "seguimiento-cosechas",
    )
    herramientas = Herramientas(tmp_path / "h", novedades=False)
    servicio = ServicioPresentaciones(
        raiz=tmp_path / "artefactos",
        raiz_skills_dir=catalogo,
        fabrica_dependencias=lambda _modo: herramientas.dependencias(),
        ejecutor=EjecutorInmediato(),
    )

    trabajo = servicio.solicitar_skill(
        ANA,
        base="seguimiento-cosechas",
        nombre="Reporte-Trimestral",
        motivo="Lo pide el comité trimestral",
        formato="docx",
        cohorte="202401",
        corte="202609",
        mob_min=0,
        mob_max=6,
        redaccion="plantilla",
    )
    pausa = servicio.obtener(LIDER, trabajo.id)

    assert pausa.skill == "reporte-trimestral"
    assert pausa.estado == "aprobacion_skill"
    assert pausa.pendiente["diff"]["base"] == "seguimiento-cosechas"
    assert pausa.pendiente["motivo"] == "Lo pide el comité trimestral"
    assert pausa.ruta_pptx.endswith(".docx")
    assert (catalogo / "borradores" / "ana" / "reporte-trimestral-1.0.0").is_dir()
    assert not (catalogo / "aprobadas" / "reporte-trimestral").exists()

    servicio.decidir(LIDER, trabajo.id, decision="aprobar")
    assert servicio.obtener(ANA, trabajo.id).estado == "aprobacion_publicacion"


def test_pedir_skill_valida_rol_base_y_nombre(servicio) -> None:
    with pytest.raises(ServicioError) as rol:
        servicio.solicitar_skill(LIDER, base="seguimiento-cosechas", nombre="x-y", motivo="m")
    assert rol.value.estado_http == 403
    with pytest.raises(ServicioError) as base:
        servicio.solicitar_skill(ANA, base="no-existe", nombre="x-y", motivo="m")
    assert base.value.estado_http == 404
    with pytest.raises(ServicioError) as tomada:
        servicio.solicitar_skill(
            ANA, base="seguimiento-cosechas", nombre="rentabilidad", motivo="m"
        )
    assert tomada.value.estado_http == 409


def test_un_archivo_ocupado_no_deja_el_trabajo_atorado(tmp_path, monkeypatch) -> None:
    """En Windows ``replace`` falla si el portal tiene abierto trabajo.json en ese instante."""
    import os

    import basecards.presentaciones.servicio as modulo

    real = os.replace
    fallos = {"restantes": 7}

    def ocupado(origen, destino):
        if fallos["restantes"] > 0 and str(destino).endswith("trabajo.json"):
            fallos["restantes"] -= 1
            raise PermissionError("archivo en uso")
        return real(origen, destino)

    monkeypatch.setattr(modulo.os, "replace", ocupado)
    monkeypatch.setattr(modulo, "ESCRITURA_ESPERA_S", 0)
    servicio = ServicioPresentaciones(
        raiz=tmp_path, fabrica_dependencias=_dependencias_falsas, ejecutor=EjecutorInmediato()
    )

    trabajo = servicio.obtener(ANA, _iniciar(servicio).id)

    assert fallos["restantes"] == 0
    assert trabajo.estado == "aprobacion_publicacion"
    assert not list(tmp_path.rglob("*.tmp"))


def test_un_trabajo_que_nadie_corre_pasa_a_error(tmp_path) -> None:
    from datetime import timedelta

    class SinCorrer:
        def submit(self, fn, *args, **kwargs):
            return None

    servicio = ServicioPresentaciones(
        raiz=tmp_path, fabrica_dependencias=_dependencias_falsas, ejecutor=SinCorrer()
    )
    trabajo = _iniciar(servicio)

    assert servicio.obtener(ANA, trabajo.id).estado == "en_proceso"  # lo corre este proceso

    servicio._activos.clear()  # como tras reiniciar el portal
    reciente = servicio.obtener(ANA, trabajo.id)
    assert reciente.estado == "en_proceso"  # todavía puede estar corriendo en otro proceso

    viejo = servicio._buscar(trabajo.id)
    viejo.actualizado = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    (servicio._carpeta(viejo.user_id, viejo.id) / "trabajo.json").write_text(
        json.dumps(viejo.a_dict()), encoding="utf-8"
    )

    final = servicio.obtener(ANA, trabajo.id)
    assert final.estado == "error" and final.error["codigo"] == "E-PRE-007"
    assert [t.estado for t in servicio.listar(ANA)] == ["error"]
