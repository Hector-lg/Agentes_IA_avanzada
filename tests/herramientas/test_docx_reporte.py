"""Reporte Word por secciones de skill: armado, cifras verificables y conversión."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from basecards.herramientas.conversion import (
    ConversionError,
    ResultadoComando,
    documento_convertir,
)
from basecards.herramientas.docx_reporte import (
    cifras_esperadas_reporte,
    reporte_docx_ensamblar,
    tabla_de_grafica,
)
from basecards.herramientas.verificacion import documento_verificar_cifras

RAIZ_REPO = Path(__file__).resolve().parents[2]
SKILL = RAIZ_REPO / "skills" / "aprobadas" / "seguimiento-cosechas"
CUBO = RAIZ_REPO / "data" / "cortes" / "202609" / "base_cards.parquet"

METRICAS = {"{{m.tasa_over30.202401.MOB6|pct2}}": 0.0866, "{{m.volumen.202401.MOB0|int}}": 1200}
CONTENIDO = {
    "portada": {"titulo": "Seguimiento de cosechas", "subtitulo": "Corte 202609"},
    "resumen_ejecutivo": {
        "titulo": "Resumen ejecutivo",
        "vinetas": ["La cosecha 202401 cerró con Over30 de {{m.tasa_over30.202401.MOB6|pct2}}."],
    },
    "volumen_cosecha": {
        "titulo": "La cosecha 202401 abrió {{m.volumen.202401.MOB0|int}} cuentas",
        "vinetas": ["El volumen se concentra en las cosechas recientes."],
    },
    "siguientes_pasos": {"titulo": "Siguientes pasos", "vinetas": ["Revisar las cohortes."]},
}
GRAFICAS = {
    "volumen_cosecha": {
        "categorias": ["202401", "202402"],
        "series": {"Cuentas": [1200, 950]},
    }
}
TABLAS = {
    "fuera_intervalo": {
        "columnas": ["VINTAGE", "STRATEGY", "observado"],
        "filas": [["202401", "DARIA 2.0", 0.0866]],
        "formatos": {"observado": "pct2"},
    }
}


def _armar(tmp_path: Path) -> Path:
    return reporte_docx_ensamblar(
        SKILL,
        tmp_path / "reporte.docx",
        metricas=METRICAS,
        contenido=CONTENIDO,
        graficas=GRAFICAS,
        tablas=TABLAS,
        corte="202609",
    )


def test_arma_portada_secciones_imagen_y_tablas(tmp_path: Path) -> None:
    doc = Document(str(_armar(tmp_path)))
    textos = [p.text for p in doc.paragraphs]

    assert textos[1] == "Seguimiento de cosechas"  # el primer párrafo es el logo
    assert "Corte 202609" in textos
    assert "La cosecha 202401 abrió 1,200 cuentas" in textos
    assert any("8.66%" in t for t in textos)
    assert not any("{{m." in t for t in textos)
    assert len(doc.inline_shapes) == 2  # el logo y la gráfica de volumen
    celdas = [c.text for t in doc.tables for fila in t.rows for c in fila.cells]
    assert {"Cuentas", "1,200", "950", "8.66%", "DARIA 2.0"} <= set(celdas)
    assert (tmp_path / "graficas" / "volumen_cosecha.png").is_file()


def test_el_reporte_verifica_con_cero_discrepancias(tmp_path: Path) -> None:
    ruta = _armar(tmp_path)
    esperadas, etiquetas = cifras_esperadas_reporte(
        SKILL, metricas=METRICAS, contenido=CONTENIDO, graficas=GRAFICAS, tablas=TABLAS
    )

    resultado = documento_verificar_cifras(ruta, esperadas, etiquetas=etiquetas)

    assert resultado.discrepancias == 0, resultado.detalle


def test_una_cifra_cambiada_se_detecta(tmp_path: Path) -> None:
    ruta = _armar(tmp_path)
    esperadas, etiquetas = cifras_esperadas_reporte(
        SKILL,
        metricas=METRICAS,
        contenido=CONTENIDO,
        graficas={
            "volumen_cosecha": {
                "categorias": ["202401", "202402"],
                "series": {"Cuentas": [1200, 999]},
            }
        },
        tablas=TABLAS,
    )

    assert documento_verificar_cifras(ruta, esperadas, etiquetas=etiquetas).discrepancias > 0


def test_tabla_de_grafica_usa_el_formato_de_cada_metrica() -> None:
    tabla = tabla_de_grafica(SKILL, "volumen_cosecha", GRAFICAS["volumen_cosecha"])

    assert tabla["columnas"] == ["VINTAGE", "Cuentas"]
    assert tabla["filas"] == [["202401", 1200], ["202402", 950]]
    assert tabla["formatos"] == {"Cuentas": "int"}


def test_la_salida_debe_ser_docx(tmp_path: Path) -> None:
    from basecards.herramientas.docx_ensamblar import DocxError

    with pytest.raises(DocxError):
        reporte_docx_ensamblar(SKILL, tmp_path / "x.pptx", metricas=METRICAS)


def test_docx_se_convierte_a_pdf_en_el_sandbox(tmp_path: Path) -> None:
    origen = _armar(tmp_path)
    llamadas = []

    class Runner:
        def ejecutar(self, comando, argumentos, *, timeout_s=0):
            llamadas.append((comando, list(argumentos)))
            (Path(argumentos[argumentos.index("--outdir") + 1]) / "reporte.pdf").write_bytes(
                b"%PDF"
            )
            return ResultadoComando(codigo=0)

    documento_convertir(origen, tmp_path / "pdf" / "reporte.pdf", runner=Runner())

    assert llamadas[0][0] == "soffice"
    assert (tmp_path / "pdf" / "reporte.pdf").is_file()


def test_otro_formato_sigue_rechazado(tmp_path: Path) -> None:
    falso = tmp_path / "nota.txt"
    falso.write_text("hola", encoding="utf-8")
    with pytest.raises(ConversionError):
        documento_convertir(falso, tmp_path / "nota.pdf", runner=object())


@pytest.mark.skipif(not CUBO.is_file(), reason="no hay cubo local del corte 202609")
def test_reporte_real_sin_discrepancias(tmp_path: Path) -> None:
    from basecards.herramientas.graficas import graficas_generar
    from basecards.herramientas.metricas import metricas_calcular
    from basecards.herramientas.pptx_ensamblar import leer_secciones_skill

    metricas = metricas_calcular(SKILL, "202401", 0, 6, datos=CUBO)
    marcador = next(iter(metricas))
    graficas, tablas, contenido = {}, {}, {}
    for seccion in leer_secciones_skill(SKILL):
        if seccion.tipo == "portada":
            contenido[seccion.clave] = {"titulo": seccion.titulo}
        elif seccion.tipo in {"resumen", "cierre", "texto"}:
            contenido[seccion.clave] = {"titulo": seccion.titulo, "vinetas": [f"Valor {marcador}."]}
        else:
            datos = graficas_generar(
                SKILL, seccion.clave, "202401", metricas, datos=CUBO, salida_dir=tmp_path / "g"
            )
            if isinstance(datos, dict) and "tabla" in datos:
                tablas[seccion.clave] = datos["tabla"]
            else:
                graficas[seccion.clave] = datos

    ruta = reporte_docx_ensamblar(
        SKILL,
        tmp_path / "real.docx",
        metricas=metricas,
        contenido=contenido,
        graficas=graficas,
        tablas=tablas,
        corte="202609",
    )
    esperadas, etiquetas = cifras_esperadas_reporte(
        SKILL, metricas=metricas, contenido=contenido, graficas=graficas, tablas=tablas
    )
    resultado = documento_verificar_cifras(ruta, esperadas, etiquetas=etiquetas)

    assert resultado.discrepancias == 0, resultado.detalle[:5]
