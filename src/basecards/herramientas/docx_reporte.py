"""Reporte en Word (``.docx``) armado desde las secciones de una skill (E6).

Es el equivalente de ``pptx_ensamblar`` para las skills que declaran ``salidas: [docx, ...]``.
Recibe lo mismo que el ensamblador de PowerPoint (métricas, contenido por sección, gráficas y
tablas) y produce un reporte con portada, resumen, una sección por gráfica o tabla y siguientes
pasos, con la plantilla y la paleta de ``config/branding/``.

No calcula ni redacta. Las cifras del texto llegan como marcadores ``{{m.*}}`` y se sustituyen
aquí (RB-04). Las gráficas nativas se dibujan como imagen y, debajo, se pone la tabla de sus
datos con el formato de cada métrica; así ``documento_verificar_cifras`` revisa cada número del
reporte (RB-06). ``cifras_esperadas_reporte`` arma el mapa de cifras esperadas con esa misma
regla.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt

from basecards.herramientas.cifras import cifras_esperadas
from basecards.herramientas.docx_ensamblar import (
    PLANTILLA_FALLBACK,
    DocxError,
    _abrir_plantilla,
    _cargar_branding,
    _celda,
    _color,
    _configurar_pagina,
    _espacio,
    _limpiar_cuerpo,
    _parrafo,
    _sustituir,
    _tabla,
    _tamano,
)
from basecards.herramientas.pptx_ensamblar import (
    LOGO_RUTA,
    _cargar_charts,
    _leer_titulo_skill,
    _texto_celda,
    leer_secciones_skill,
)

ANCHO_IMAGEN_PULGADAS = 6.4
ANCHO_LOGO_PULGADAS = 1.6
TIPOS_BARRAS = {"barras", "columnas"}


# ---------------------------------------------------------------------------
# Tablas de datos de las gráficas (lo que se ve y lo que se verifica)
# ---------------------------------------------------------------------------


def _formatos_metricas(skill_ruta: Path) -> dict[str, str]:
    archivo = skill_ruta / "metrics.yaml"
    if not archivo.is_file():
        return {}
    datos = yaml.safe_load(archivo.read_text(encoding="utf-8")) or {}
    return {
        str(nombre): str(definicion.get("formato"))
        for nombre, definicion in (datos.get("metricas") or {}).items()
        if isinstance(definicion, Mapping) and definicion.get("formato")
    }


def tabla_de_grafica(
    skill_ruta: Path | str, nombre: str, datos: Mapping[str, Any]
) -> dict[str, Any]:
    """Categorías y series de una gráfica nativa como tabla con el formato de cada métrica."""
    ruta = Path(skill_ruta).expanduser().resolve()
    definiciones, _ = _cargar_charts(ruta)
    definicion = definiciones.get(nombre, {})
    formatos = _formatos_metricas(ruta)
    formato_de: dict[str, str] = {}
    for serie in definicion.get("series") or []:
        etiqueta = serie.get("etiqueta") or serie.get("metrica")
        if serie.get("metrica") in formatos:
            formato_de[str(etiqueta)] = formatos[serie["metrica"]]
    categorias = [str(c) for c in datos.get("categorias", [])]
    series = {str(k): list(v) for k, v in (datos.get("series") or {}).items()}
    columnas = [str(definicion.get("eje_x") or "Categoría"), *series]
    filas = [
        [categoria, *(valores[indice] for valores in series.values())]
        for indice, categoria in enumerate(categorias)
    ]
    return {
        "columnas": columnas,
        "filas": filas,
        "formatos": {s: formato_de[s] for s in series if s in formato_de},
    }


def _tablas_del_reporte(
    skill_ruta: Path,
    graficas: Mapping[str, Any],
    tablas: Mapping[str, Any],
) -> dict[str, Any]:
    todas = dict(tablas)
    for nombre, datos in graficas.items():
        if isinstance(datos, Mapping) and datos.get("series"):
            todas[f"datos_{nombre}"] = tabla_de_grafica(skill_ruta, nombre, datos)
    return todas


def cifras_esperadas_reporte(
    skill_ruta: Path | str,
    *,
    metricas: Mapping[str, float | int],
    contenido: Mapping[str, Any] | None = None,
    graficas: Mapping[str, Any] | None = None,
    tablas: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[dict[str, float], tuple[str, ...]]:
    """Como ``cifras_esperadas``, pero las series de las gráficas se esperan formateadas.

    En el ``.pptx`` las series viven crudas en el XML de la gráfica nativa; en el ``.docx``
    se leen de la tabla de datos que acompaña a la imagen, con el formato de su métrica.
    """
    ruta = Path(skill_ruta).expanduser().resolve()
    return cifras_esperadas(
        ruta,
        metricas=metricas,
        contenido=contenido,
        graficas={},
        tablas=_tablas_del_reporte(ruta, graficas or {}, tablas or {}),
    )


# ---------------------------------------------------------------------------
# Escritura
# ---------------------------------------------------------------------------


def _texto(valor: Any, metricas: Mapping[str, float | int], campo: str) -> str:
    if not isinstance(valor, str):
        raise DocxError("E-DOC-020", f"{campo} debe ser texto")
    return _sustituir(valor.strip(), metricas, campo)


def _vinetas(
    doc: Document,
    vinetas: Sequence[str],
    branding: Mapping[str, Any],
    metricas: Mapping[str, float | int],
    campo: str,
) -> None:
    for vineta in vinetas:
        texto = _texto(vineta, metricas, campo)
        if texto:
            _parrafo(doc, texto, "List Bullet", branding)


def _titulo_seccion(doc: Document, texto: str, branding: Mapping[str, Any]) -> None:
    _parrafo(
        doc,
        texto,
        "Heading 1",
        branding,
        tamano=_tamano(branding, "subtitulo", 12) + 2,
        color=_color(branding, "primario"),
        negrita=True,
    )


def _escribir_tabla(
    doc: Document,
    datos: Mapping[str, Any],
    branding: Mapping[str, Any],
    metricas: Mapping[str, float | int],
    *,
    max_filas: int | None = None,
) -> None:
    columnas = [str(c) for c in datos.get("columnas") or []]
    filas = list(datos.get("filas") or [])
    formatos = dict(datos.get("formatos") or {})
    if not columnas:
        raise DocxError("E-DOC-040", "la tabla necesita columnas")
    if filas and isinstance(filas[0], Mapping):
        filas = [[fila.get(c, "") for c in columnas] for fila in filas]
    if max_filas:
        filas = filas[:max_filas]
    tamano = _tamano(branding, "tabla", 9)
    tabla = _tabla(doc, len(filas) + 1, len(columnas))
    for indice, columna in enumerate(columnas):
        _celda(
            tabla.cell(0, indice),
            columna,
            branding,
            tamano,
            _color(branding, "fondo"),
            negrita=True,
            relleno=_color(branding, "primario"),
        )
    for numero, fila in enumerate(filas, start=1):
        relleno = _color(branding, "neutro_claro") if numero % 2 else None
        for indice, valor in enumerate(fila):
            es_numero = isinstance(valor, (int, float)) and not isinstance(valor, bool)
            _celda(
                tabla.cell(numero, indice),
                _texto_celda(valor, formatos.get(columnas[indice]), metricas),
                branding,
                tamano,
                _color(branding, "texto"),
                alineacion=WD_ALIGN_PARAGRAPH.RIGHT if es_numero else WD_ALIGN_PARAGRAPH.LEFT,
                relleno=relleno,
            )
    _espacio(doc, 4)


def _dibujar_grafica(
    nombre: str,
    definicion: Mapping[str, Any],
    datos: Mapping[str, Any],
    branding: Mapping[str, Any],
    destino: Path,
) -> Path:
    """PNG de una gráfica nativa (barras, columnas o líneas) con la paleta del branding."""
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt

    paleta = branding.get("paleta", {})
    colores = [paleta.get("primario", "#104B84"), paleta.get("acento", "#EC2023")]
    categorias = [str(c) for c in datos.get("categorias", [])]
    series = {str(k): list(v) for k, v in (datos.get("series") or {}).items()}
    figura, eje = plt.subplots(figsize=(8, 3.6), dpi=150)
    posiciones = range(len(categorias))
    ancho = 0.8 / max(1, len(series))
    for indice, (etiqueta, valores) in enumerate(series.items()):
        color = colores[indice % len(colores)]
        if definicion.get("tipo") in TIPOS_BARRAS:
            desplazados = [p + (indice - (len(series) - 1) / 2) * ancho for p in posiciones]
            eje.bar(desplazados, valores, width=ancho, color=color, label=etiqueta)
        else:
            eje.plot(list(posiciones), valores, color=color, marker="o", label=etiqueta)
    eje.set_xticks(list(posiciones), categorias, rotation=45 if len(categorias) > 6 else 0)
    eje.spines[["top", "right"]].set_visible(False)
    if len(series) > 1:
        eje.legend(frameon=False)
    figura.tight_layout()
    destino.mkdir(parents=True, exist_ok=True)
    salida = destino / f"{nombre}.png"
    figura.savefig(salida)
    plt.close(figura)
    return salida


def _imagen(doc: Document, ruta: Path, nombre: str) -> None:
    if not ruta.is_file():
        raise DocxError("E-DOC-041", f"no existe la imagen de la gráfica {nombre}: {ruta}")
    doc.add_picture(str(ruta), width=Inches(ANCHO_IMAGEN_PULGADAS))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER


def _fuente(doc: Document, estilos: Mapping[str, Any], corte: str | None, branding) -> None:
    plantilla = estilos.get("fuente_datos")
    if not isinstance(plantilla, str) or not plantilla.strip():
        return
    texto = (
        plantilla.replace("{corte}", corte)
        if corte
        else plantilla.replace(", corte {corte}", "").replace("{corte}", "")
    )
    _parrafo(doc, texto, "Normal", branding, tamano=_tamano(branding, "pie", 8), cursiva=True)


def _pie_reporte(doc: Document, branding: Mapping[str, Any]) -> None:
    """El pie de la plantilla es el del memo RC-05 (con folio y páginas): aquí va uno sin cifras."""
    for seccion in doc.sections:
        parrafos = seccion.footer.paragraphs
        for parrafo in parrafos[1:]:
            parrafo._p.getparent().remove(parrafo._p)
        pie = parrafos[0] if parrafos else seccion.footer.add_paragraph()
        for run in list(pie.runs):
            run._r.getparent().remove(run._r)
        for hijo in list(pie._p):
            if hijo.tag.endswith(("}fldSimple", "}hyperlink")):
                pie._p.remove(hijo)
        run = pie.add_run("Banamex · Base Cards · Reporte generado por el agente de presentaciones")
        run.font.size = Pt(_tamano(branding, "pie", 8))


def reporte_docx_ensamblar(
    skill_ruta: Path | str,
    salida: Path | str,
    *,
    metricas: Mapping[str, float | int],
    contenido: Mapping[str, Mapping[str, Any]] | None = None,
    graficas: Mapping[str, Any] | None = None,
    tablas: Mapping[str, Mapping[str, Any]] | None = None,
    corte: str | None = None,
    plantilla: Path | str | None = None,
) -> Path:
    """Ensambla el reporte ``.docx`` de la skill y devuelve su ruta.

    Misma firma que ``pptx_ensamblar``: el grafo cambia de ensamblador según el formato de la
    skill sin cambiar sus datos.
    """
    ruta = Path(skill_ruta).expanduser().resolve()
    destino = Path(salida).expanduser()
    if destino.suffix.lower() != ".docx":
        raise DocxError("E-DOC-050", f"la salida debe terminar en .docx: {destino}", "salida")
    destino = destino.resolve()
    contenido = contenido or {}
    graficas = graficas or {}
    tablas = tablas or {}

    branding = _cargar_branding()
    doc = _abrir_plantilla(Path(plantilla) if plantilla else PLANTILLA_FALLBACK)
    _limpiar_cuerpo(doc)
    _configurar_pagina(doc, branding)
    _pie_reporte(doc, branding)
    definiciones, estilos = _cargar_charts(ruta)

    for seccion in leer_secciones_skill(ruta):
        datos = contenido.get(seccion.clave) or {}
        if not isinstance(datos, Mapping):
            raise DocxError("E-DOC-020", f"la sección {seccion.clave!r} debe ser un mapa")
        if seccion.tipo == "portada":
            if LOGO_RUTA.is_file():
                doc.add_picture(str(LOGO_RUTA), width=Inches(ANCHO_LOGO_PULGADAS))
            titulo = _texto(datos.get("titulo") or _leer_titulo_skill(ruta), metricas, "portada")
            _parrafo(
                doc,
                titulo,
                "Title",
                branding,
                tamano=_tamano(branding, "titulo", 20) + 6,
                color=_color(branding, "primario"),
                negrita=True,
            )
            subtitulo = datos.get("subtitulo") or (f"Corte {corte}" if corte else "")
            if subtitulo:
                _parrafo(doc, _texto(subtitulo, metricas, "portada"), "Subtitle", branding)
            continue

        _titulo_seccion(
            doc, _texto(datos.get("titulo") or seccion.titulo, metricas, seccion.clave), branding
        )
        recurso = seccion.recurso
        definicion = definiciones.get(recurso or "", {})
        if recurso and recurso in tablas:
            _escribir_tabla(
                doc, tablas[recurso], branding, metricas, max_filas=definicion.get("max_filas")
            )
            _fuente(doc, estilos, corte, branding)
        elif recurso and recurso in graficas:
            grafica = graficas[recurso]
            if isinstance(grafica, (str, Path)):
                _imagen(doc, Path(grafica), recurso)
            elif isinstance(grafica, Mapping) and grafica.get("series"):
                imagen = _dibujar_grafica(
                    recurso, definicion, grafica, branding, destino.parent / "graficas"
                )
                _imagen(doc, imagen, recurso)
                _escribir_tabla(doc, tabla_de_grafica(ruta, recurso, grafica), branding, metricas)
            else:
                raise DocxError("E-DOC-041", f"la gráfica {recurso!r} no tiene datos")
            _fuente(doc, estilos, corte, branding)
        _vinetas(doc, datos.get("vinetas") or [], branding, metricas, seccion.clave)
        if datos.get("nota"):
            _parrafo(
                doc,
                _texto(datos["nota"], metricas, seccion.clave),
                "Normal",
                branding,
                tamano=_tamano(branding, "pie", 8),
                cursiva=True,
            )

    textos = [p.text for p in doc.paragraphs] + [
        c.text for t in doc.tables for fila in t.rows for c in fila.cells
    ]
    if any("{{m." in texto for texto in textos):
        raise DocxError("E-DOC-030", "quedó un marcador sin sustituir en el reporte")
    doc.core_properties.title = _leer_titulo_skill(ruta)
    doc.core_properties.author = "basecards"
    destino.parent.mkdir(parents=True, exist_ok=True)
    try:
        doc.save(str(destino))
        Document(str(destino))
    except Exception as exc:
        raise DocxError("E-DOC-050", f"no se pudo guardar {destino}: {exc}", "salida") from exc
    return destino


__all__ = ["cifras_esperadas_reporte", "reporte_docx_ensamblar", "tabla_de_grafica"]
