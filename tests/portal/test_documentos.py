# ruff: noqa: F811 - `portal` es la fixture de test_portal
"""E6 Documentos: generar, revisar, descargar y aprobar desde el portal.

El servicio corre con las herramientas falsas del grafo y en el mismo hilo. En modo local la
página lo usa directo; con login, `BackendAPI` se sustituye por el mismo servicio para no
levantar la API.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from basecards.agentes.presentaciones.grafo import PresentacionesDependencies
from basecards.portal import presentaciones as pres
from basecards.portal.cliente import SesionExpirada
from basecards.portal.sesion import Usuario
from basecards.presentaciones.servicio import ServicioPresentaciones
from tests.portal.test_portal import claims, portal  # noqa: F401 - fixture del portal
from tests.presentaciones.test_servicio import EjecutorInmediato, _dependencias_falsas

PAGINA = "paginas/documentos.py"


@pytest.fixture
def servicio(tmp_path: Path) -> ServicioPresentaciones:
    return ServicioPresentaciones(
        raiz=tmp_path / "artefactos",
        fabrica_dependencias=_dependencias_falsas,
        ejecutor=EjecutorInmediato(),
    )


@pytest.fixture
def local(portal, servicio, monkeypatch):
    """Portal en modo local con el servicio de prueba."""
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    monkeypatch.setenv("PORTAL_REDACCION_PRUEBA", "1")  # sin LLM en las pruebas
    monkeypatch.setattr(pres, "servicio_local", lambda: servicio)
    del portal.secrets["auth"]
    return portal


def _generar(at):
    at = at.run().switch_page(PAGINA).run()
    at.button(key="FormSubmitter:generar-Generar").click()
    return at.run()


def test_la_pagina_aparece_en_la_barra(local):
    at = local.run()
    assert "`E6` Documentos" in [e.proto.label for e in at.get("page_link")]


def test_sin_trabajos_invita_a_generar(local):
    at = local.run().switch_page(PAGINA).run()
    assert not at.exception
    assert at.title[0].value == "Documentos"
    assert "Aún no tienes documentos" in at.info[0].value
    assert any(o.startswith("seguimiento-cosechas ") for o in at.selectbox[0].options)


def test_generar_revisar_y_aprobar(local, servicio):
    at = _generar(local)
    assert not at.exception

    html = " ".join(h.proto.body for h in at.get("html"))
    assert "Espera tu aprobación" in html
    assert "Texto de prueba" in html
    assert "0 discrepancias" in html
    assert [b.proto.label for b in at.get("download_button")] == ["Descargar .pptx (borrador)"]
    assert any("vista previa no está disponible" in c.value for c in at.caption)

    at.text_area(key=next(k for k in _claves(at) if k.startswith("comentarios-"))).input("Ok")
    at.button(key="d-aprobar").click().run()
    assert not at.exception

    trabajo = servicio.listar(pres.BackendLocal(servicio, _local()).quien)[0]
    assert trabajo.estado == "publicado"
    assert trabajo.decisiones[0]["comentarios"] == "Ok"
    html = " ".join(h.proto.body for h in at.get("html"))
    assert "Publicado" in html
    assert [b.proto.label for b in at.get("download_button")] == ["Descargar .pptx"]


def test_pedir_ajustes_no_publica(local, servicio):
    at = _generar(local)
    at.button(key="d-solicitar_cambios").click().run()

    html = " ".join(h.proto.body for h in at.get("html"))
    assert "Ajustes pedidos" in html
    assert [t.estado for t in servicio.listar(pres.BackendLocal(servicio, _local()).quien)] == [
        "cambios_solicitados"
    ]


def test_con_login_usa_la_api_con_el_token(portal, servicio, monkeypatch):
    tokens: list[str] = []

    def backend(usuario):
        tokens.append(usuario.token)
        return pres.BackendLocal(servicio, usuario)

    monkeypatch.setattr(pres, "backend_para", backend)
    portal.user = claims("analista")
    at = portal.run().switch_page(PAGINA).run()

    assert not at.exception
    assert "token-de-ana" in tokens


def test_token_vencido_lo_avisa(portal, monkeypatch):
    class Vencido:
        def skills(self):
            raise SesionExpirada("El token expiró.")

    monkeypatch.setattr(pres, "backend_para", lambda usuario: Vencido())
    portal.user = claims("analista")
    at = portal.run().switch_page(PAGINA).run()

    assert not at.exception
    assert "Tu sesión expiró" in at.warning[0].value


def test_auditor_no_ve_documentos(portal):
    portal.user = claims("auditor")
    at = portal.run()
    assert "`E6` Documentos" not in [e.proto.label for e in at.get("page_link")]


def test_solo_el_dueno_analista_decide_la_publicacion():
    ana = Usuario("ana", "Ana", ("analista",), "riesgo")
    lider = Usuario("lider1", "Líder", ("lider_riesgo",), "riesgo")
    publicacion = {"estado": "aprobacion_publicacion", "user_id": "ana"}
    skill = {"estado": "aprobacion_skill", "user_id": "ana"}

    assert pres.puede_decidir(publicacion, ana)
    assert not pres.puede_decidir(publicacion, lider)
    assert pres.puede_decidir(skill, lider)
    assert not pres.puede_decidir(skill, ana)


def _local() -> Usuario:
    from basecards.portal.sesion import USUARIO_LOCAL

    return USUARIO_LOCAL


def _claves(at) -> list[str]:
    return [t.key for t in at.text_area if t.key]


def test_el_lider_ve_el_diff_y_aprueba_la_skill(portal, tmp_path, monkeypatch):
    from tests.presentaciones.test_proponer_skill import Herramientas

    herramientas = Herramientas(tmp_path / "herramientas")
    servicio = ServicioPresentaciones(
        raiz=tmp_path / "artefactos",
        fabrica_dependencias=lambda _modo: herramientas.dependencias(),
        ejecutor=EjecutorInmediato(),
    )
    ana = Usuario("u-1", "Ana", ("analista",), "riesgo")
    trabajo = pres.BackendLocal(servicio, ana).crear(
        {
            "skill": "seguimiento-cosechas",
            "cohorte": "202401",
            "corte": "202609",
            "mob_min": 0,
            "mob_max": 6,
            "redaccion": "plantilla",
        }
    )
    monkeypatch.setattr(pres, "backend_para", lambda usuario: pres.BackendLocal(servicio, usuario))
    portal.user = {**claims("lider_riesgo"), "sub": "lider1", "name": "Líder"}
    at = portal.run().switch_page(PAGINA).run()

    assert not at.exception
    assert "Skill propuesta" in [s.value for s in at.subheader]
    assert any("Diff de schema.json" in e.label for e in at.expander)
    assert "Tarjeta Nueva" in " ".join(str(c.value) for c in at.code)
    assert not at.form  # el líder no genera presentaciones

    at.button(key="d-aprobar").click().run()
    assert not at.exception
    assert servicio.obtener(ana_identidad(), trabajo["id"]).estado == "aprobacion_publicacion"


def ana_identidad():
    from basecards.presentaciones.servicio import Identidad

    return Identidad("u-1", ("analista",), "riesgo")


def test_en_proceso_muestra_la_barra_de_progreso(local, servicio, monkeypatch):
    class SinCorrer:
        def submit(self, fn, *args, **kwargs):
            return None

    monkeypatch.setattr(servicio, "_ejecutor", SinCorrer())
    at = _generar(local)

    assert not at.exception
    assert at.get("progress"), "falta la barra de progreso"
    assert "Iniciando el agente" in at.get("progress")[0].proto.text


def test_selector_y_descarga_segun_el_formato():
    assert (
        pres.nombre_skill(
            {"nombre": "reporte-cosechas", "version": "1.0.0", "salidas": ["docx", "pdf"]}
        )
        == "reporte-cosechas 1.0.0 · reporte Word"
    )
    assert (
        pres.nombre_skill(
            {"nombre": "rentabilidad", "version": "1.0.0", "salidas": ["pptx", "pdf"]}
        )
        == "rentabilidad 1.0.0"
    )
    assert pres.extension("a_borrador.docx") == ".docx"
    assert pres.extension(None) == ".pptx"


def test_pedir_una_skill_desde_el_portal(portal, tmp_path, monkeypatch):
    import shutil

    from tests.presentaciones.test_proponer_skill import Herramientas

    catalogo = tmp_path / "skills"
    shutil.copytree(
        Path(__file__).resolve().parents[2] / "skills" / "aprobadas" / "seguimiento-cosechas",
        catalogo / "aprobadas" / "seguimiento-cosechas",
    )
    herramientas = Herramientas(tmp_path / "h", novedades=False)
    servicio = ServicioPresentaciones(
        raiz=tmp_path / "artefactos",
        raiz_skills_dir=catalogo,
        fabrica_dependencias=lambda _modo: herramientas.dependencias(),
        ejecutor=EjecutorInmediato(),
    )
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    monkeypatch.setenv("PORTAL_REDACCION_PRUEBA", "1")  # sin LLM en las pruebas
    monkeypatch.setattr(pres, "servicio_local", lambda: servicio)
    del portal.secrets["auth"]
    at = portal.run().switch_page(PAGINA).run()

    assert [tab.label for tab in at.tabs] == ["Generar documento", "Pedir una skill nueva"]
    entradas = [t for t in at.text_input if t.label == "Nombre de la skill"]
    entradas[0].input("reporte-comite")
    next(a for a in at.text_area if a.label == "Para qué la necesitas").input("Comité")
    next(r for r in at.radio if r.label == "Formato").set_value("docx")
    at.button(key="FormSubmitter:pedir_skill-Pedir aprobación").click().run()

    assert not at.exception
    html = " ".join(h.proto.body for h in at.get("html"))
    assert "Espera al líder de riesgo" in html
    assert any("skill nueva" in str(m.value) for m in at.markdown)


PNG_MINIMO = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d4944415478da63f8ffff3f0005fe02fea75be9d00000000049454e44ae426082"
)


def test_las_miniaturas_se_recogen_cuando_el_trabajo_ya_termino(portal, tmp_path, monkeypatch):
    def con_miniaturas(modo):
        deps = _dependencias_falsas(modo)

        def miniaturas(origen, destino, **_kwargs):
            carpeta = Path(destino)
            carpeta.mkdir(parents=True, exist_ok=True)
            rutas = []
            for n in (1, 2):
                ruta = carpeta / f"diapositiva-{n:02d}.png"
                ruta.write_bytes(PNG_MINIMO)
                rutas.append(ruta)
            return rutas

        return PresentacionesDependencies(**{**deps.__dict__, "documento_miniaturas": miniaturas})

    servicio = ServicioPresentaciones(
        raiz=tmp_path / "artefactos",
        fabrica_dependencias=con_miniaturas,
        ejecutor=EjecutorInmediato(),
        sandbox_runner=object(),
    )
    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    monkeypatch.setenv("PORTAL_REDACCION_PRUEBA", "1")  # sin LLM en las pruebas
    monkeypatch.setattr(pres, "servicio_local", lambda: servicio)
    del portal.secrets["auth"]

    at = _generar(portal)
    pendiente = [e for e in at.expander if e.label == "Miniaturas (2)"]
    assert pendiente and pendiente[0].proto.expanded  # hay que decidir: se ven

    at.button(key="d-aprobar").click().run()
    publicado = [e for e in at.expander if e.label == "Miniaturas (2)"]
    assert publicado and not publicado[0].proto.expanded  # ya terminó: recogidas


def test_la_pagina_no_ofrece_texto_de_prueba_y_usa_el_llm(portal, servicio, monkeypatch):
    pedidos = []

    class Espia:
        def skills(self):
            return [{"nombre": "seguimiento-cosechas", "version": "1.1.0", "salidas": ["pptx"]}]

        def listar(self):
            return []

        def crear(self, solicitud):
            pedidos.append(solicitud)
            return {"id": "x"}

    monkeypatch.setenv("PORTAL_SIN_LOGIN", "1")
    monkeypatch.delenv("PORTAL_REDACCION_PRUEBA", raising=False)
    monkeypatch.setattr(pres, "backend_para", lambda usuario: Espia())
    del portal.secrets["auth"]
    at = portal.run().switch_page(PAGINA).run()

    assert "Texto de prueba" not in " ".join(str(m.value) for m in at.markdown)
    assert not [r for r in at.radio if r.label == "Redacción"]
    at.button(key="FormSubmitter:generar-Generar").click().run()
    assert pedidos and pedidos[0]["redaccion"] == "llm"


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Reporte_Cosechas_Ganancias", "reporte-cosechas-ganancias"),
        ("  Riesgo Trimestral 2026 ", "riesgo-trimestral-2026"),
        ("Pérdida.esperada", "perdida-esperada"),
        ("__", ""),
        ("x", ""),
    ],
)
def test_slug_skill(texto: str, esperado: str) -> None:
    assert pres.slug_skill(texto) == esperado
    if esperado:
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]{1,63}", esperado)
