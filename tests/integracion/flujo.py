"""Flujo métricas → gráficas → .pptx → verificación, sin LLM."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from basecards.herramientas.cifras import cifras_esperadas
from basecards.herramientas.graficas import graficas_generar
from basecards.herramientas.metricas import metricas_calcular
from basecards.herramientas.pptx_ensamblar import leer_secciones_skill, pptx_ensamblar
from basecards.herramientas.verificacion import ResultadoVerificacion, documento_verificar_cifras

RAIZ_REPO = Path(__file__).resolve().parents[2]
APROBADAS = RAIZ_REPO / "skills" / "aprobadas"

# nombre -> (cohorte, mob_min, mob_max, marcador citado en el resumen)
CASOS = {
    "seguimiento-cosechas": ("202401", 0, 6, "{{m.tasa_over30.202401.MOB6|pct2}}"),
    "rentabilidad": ("todas", 12, 12, "{{m.margen_por_cuenta.todas.MOB12|mxn}}"),
}


def generar_deck(
    nombre: str, datos: Path, salida: Path, *, corte: str = "202609"
) -> ResultadoVerificacion:
    skill = APROBADAS / nombre
    cohorte, mob_min, mob_max, marcador = CASOS[nombre]
    metricas = metricas_calcular(skill, cohorte, mob_min, mob_max, datos=datos)

    graficas: dict[str, Any] = {}
    tablas: dict[str, Any] = {}
    contenido: dict[str, Any] = {}
    for seccion in leer_secciones_skill(skill):
        if seccion.tipo == "portada":
            contenido[seccion.clave] = {"titulo": seccion.titulo}
        elif seccion.tipo == "resumen":
            contenido[seccion.clave] = {"vinetas": [f"El indicador clave cerró en {marcador}."]}
        elif seccion.tipo in {"cierre", "texto"}:
            contenido[seccion.clave] = {"vinetas": ["Revisar las cohortes con peor desempeño."]}
        else:
            resultado = graficas_generar(
                skill,
                seccion.clave,
                cohorte,
                metricas,
                datos=datos,
                salida_dir=salida.parent / "graficas",
            )
            if isinstance(resultado, dict) and "tabla" in resultado:
                tablas[seccion.clave] = resultado["tabla"]
            else:
                graficas[seccion.clave] = resultado

    pptx_ensamblar(
        skill,
        salida,
        metricas=metricas,
        contenido=contenido,
        graficas=graficas,
        tablas=tablas,
        corte=corte,
    )
    esperadas, etiquetas = cifras_esperadas(
        skill, metricas=metricas, contenido=contenido, graficas=graficas, tablas=tablas
    )
    return documento_verificar_cifras(salida, esperadas, etiquetas=etiquetas)
