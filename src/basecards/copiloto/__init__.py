"""Copiloto de Riesgo y Rentabilidad (E5).

Estado, esquema de salida y nodos Triage y Reporte. El nodo Análisis, las
herramientas de lectura y el grafo completo (Triage → Análisis → Reporte →
Cierre) llegan en los issues 10 y 11.
"""

from basecards.copiloto.esquema import EsquemaError, cargar_esquema_salida, validar_salida
from basecards.copiloto.estado import (
    EstadoCopiloto,
    contexto_de_negocio,
    estado_inicial_copiloto,
)
from basecards.copiloto.nodos import (
    TEXTO_FUERA_DE_ALCANCE,
    ReporteError,
    TriageError,
    construir_tramo_triage,
    nodo_fuera_de_alcance,
    nodo_reporte,
    nodo_triage,
    ruta_tras_triage,
)

__all__ = [
    "TEXTO_FUERA_DE_ALCANCE",
    "EsquemaError",
    "EstadoCopiloto",
    "ReporteError",
    "TriageError",
    "cargar_esquema_salida",
    "construir_tramo_triage",
    "contexto_de_negocio",
    "estado_inicial_copiloto",
    "nodo_fuera_de_alcance",
    "nodo_reporte",
    "nodo_triage",
    "ruta_tras_triage",
    "validar_salida",
]
