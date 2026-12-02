"""Rutas de presentaciones: JWT, aislamiento por usuario, descarga y decisión."""

from __future__ import annotations

from pathlib import Path

import pytest

from basecards.presentaciones.servicio import ServicioPresentaciones
from tests.presentaciones.test_servicio import EjecutorInmediato, _dependencias_falsas

SOLICITUD = {
    "skill": "seguimiento-cosechas",
    "cohorte": "202401",
    "corte": "202609",
    "mob_min": 0,
    "mob_max": 12,
    "redaccion": "plantilla",
}


@pytest.fixture
def servicio(tmp_path: Path) -> ServicioPresentaciones:
    return ServicioPresentaciones(
        raiz=tmp_path,
        fabrica_dependencias=_dependencias_falsas,
        ejecutor=EjecutorInmediato(),
    )


def _cabecera(firmar, **claims) -> dict[str, str]:
    return {"Authorization": f"Bearer {firmar(**claims)}"}


def test_sin_token_es_401(fabrica, servicio) -> None:
    with fabrica(presentaciones=servicio) as http:
        assert http.get("/presentaciones").status_code == 401
        assert http.post("/presentaciones", json=SOLICITUD).status_code == 401


def test_lista_skills_aprobadas(fabrica, firmar, servicio) -> None:
    with fabrica(presentaciones=servicio) as http:
        respuesta = http.get("/presentaciones/skills", headers=_cabecera(firmar))

    assert respuesta.status_code == 200
    assert {"seguimiento-cosechas", "rentabilidad"} <= {s["nombre"] for s in respuesta.json()}


def test_genera_descarga_y_aprueba(fabrica, firmar, servicio) -> None:
    cabecera = _cabecera(firmar)
    with fabrica(presentaciones=servicio) as http:
        creado = http.post("/presentaciones", json=SOLICITUD, headers=cabecera)
        assert creado.status_code == 202
        trabajo_id = creado.json()["id"]

        detalle = http.get(f"/presentaciones/{trabajo_id}", headers=cabecera).json()
        assert detalle["estado"] == "aprobacion_publicacion"
        assert detalle["verificacion"]["discrepancias"] == 0
        ruta = detalle["pendiente"]["ruta"]
        assert ruta.endswith("_borrador.pptx")
        assert "/" not in ruta and "\\" not in ruta

        archivo = http.get(f"/presentaciones/{trabajo_id}/archivo", headers=cabecera)
        assert archivo.status_code == 200
        assert archivo.content == b"pptx-falso"
        assert "attachment" in archivo.headers["content-disposition"]

        decision = http.post(
            f"/presentaciones/{trabajo_id}/decision",
            json={"decision": "aprobar", "comentarios": "ok"},
            headers=cabecera,
        )
        assert decision.status_code == 202
        final = http.get(f"/presentaciones/{trabajo_id}", headers=cabecera).json()

    assert final["estado"] == "publicado"
    assert final["archivo_pptx"] == "seguimiento-cosechas_202609.pptx"
    assert final["tiene_pdf"] is False


def test_otro_usuario_recibe_404(fabrica, firmar, servicio) -> None:
    with fabrica(presentaciones=servicio) as http:
        trabajo_id = http.post("/presentaciones", json=SOLICITUD, headers=_cabecera(firmar)).json()[
            "id"
        ]
        ajeno = _cabecera(firmar, sub="usr-2")
        assert http.get(f"/presentaciones/{trabajo_id}", headers=ajeno).status_code == 404
        assert http.get(f"/presentaciones/{trabajo_id}/archivo", headers=ajeno).status_code == 404
        assert http.get("/presentaciones", headers=ajeno).json() == []


def test_sin_rol_analista_es_403(fabrica, firmar, servicio) -> None:
    with fabrica(presentaciones=servicio) as http:
        respuesta = http.post(
            "/presentaciones", json=SOLICITUD, headers=_cabecera(firmar, roles=["auditor"])
        )
    assert respuesta.status_code == 403


def test_con_llm_caido_solo_se_permite_la_redaccion_de_prueba(fabrica, firmar, servicio) -> None:
    def sin_ventana(_settings, cliente=None):
        from basecards.plataforma.llm import LLMError

        raise LLMError("sin LLM")

    with fabrica(presentaciones=servicio, verificar=sin_ventana) as http:
        con_llm = http.post(
            "/presentaciones", json={**SOLICITUD, "redaccion": "llm"}, headers=_cabecera(firmar)
        )
        de_prueba = http.post("/presentaciones", json=SOLICITUD, headers=_cabecera(firmar))

    assert con_llm.status_code == 503
    assert de_prueba.status_code == 202


def test_cuerpo_invalido_es_422(fabrica, firmar, servicio) -> None:
    with fabrica(presentaciones=servicio) as http:
        respuesta = http.post(
            "/presentaciones", json={**SOLICITUD, "cohorte": "24"}, headers=_cabecera(firmar)
        )
    assert respuesta.status_code == 422


def test_pedir_skill_nueva(fabrica, firmar, tmp_path) -> None:
    import shutil

    catalogo = tmp_path / "skills"
    shutil.copytree(
        Path(__file__).resolve().parents[2] / "skills" / "aprobadas" / "seguimiento-cosechas",
        catalogo / "aprobadas" / "seguimiento-cosechas",
    )
    servicio = ServicioPresentaciones(
        raiz=tmp_path / "artefactos",
        raiz_skills_dir=catalogo,
        fabrica_dependencias=_dependencias_falsas,
        ejecutor=EjecutorInmediato(),
    )
    cuerpo = {
        "base": "seguimiento-cosechas",
        "nombre": "reporte-comite",
        "motivo": "Comité de riesgo",
        "formato": "docx",
        "redaccion": "plantilla",
    }
    with fabrica(presentaciones=servicio) as http:
        creado = http.post("/presentaciones/skills", json=cuerpo, headers=_cabecera(firmar))
        repetido = http.post("/presentaciones/skills", json=cuerpo, headers=_cabecera(firmar))
        invalido = http.post(
            "/presentaciones/skills",
            json={**cuerpo, "nombre": "Mal Nombre"},
            headers=_cabecera(firmar),
        )

    assert creado.status_code == 202
    assert creado.json()["skill"] == "reporte-comite"
    assert repetido.status_code == 409
    assert invalido.status_code == 422
