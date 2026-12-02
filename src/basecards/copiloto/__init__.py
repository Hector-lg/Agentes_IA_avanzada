"""Copiloto de Riesgo y Rentabilidad (E5).

Estado, esquema de salida y el grafo ``triage → analisis → reporte → cierre``.
``POST /copiloto/preguntar`` arranca este grafo cuando el proceso de la API lo compiló.
"""

from basecards.copiloto.confianza import (
    CONFIANZA_MIN,
    calcular_confianza,
    requiere_revision_humana,
)
from basecards.copiloto.esquema import (
    EsquemaError,
    cargar_esquema_salida,
    validar_salida,
    validar_salida_conversacional,
)
from basecards.copiloto.estado import (
    EstadoCopiloto,
    contexto_de_negocio,
    estado_inicial_copiloto,
)
from basecards.copiloto.grafo import construir_grafo_copiloto
from basecards.copiloto.nodos import (
    TEXTO_FUERA_DE_ALCANCE,
    ReporteError,
    TriageError,
    construir_tramo_triage,
    nodo_ayuda,
    nodo_cierre,
    nodo_fuera_de_alcance,
    nodo_reporte,
    nodo_triage,
    ruta_tras_triage,
)

__all__ = [
    "CONFIANZA_MIN",
    "TEXTO_FUERA_DE_ALCANCE",
    "EsquemaError",
    "EstadoCopiloto",
    "ReporteError",
    "TriageError",
    "calcular_confianza",
    "cargar_esquema_salida",
    "construir_grafo_copiloto",
    "construir_tramo_triage",
    "contexto_de_negocio",
    "estado_inicial_copiloto",
    "nodo_ayuda",
    "nodo_cierre",
    "nodo_fuera_de_alcance",
    "nodo_reporte",
    "nodo_triage",
    "requiere_revision_humana",
    "ruta_tras_triage",
    "validar_salida",
    "validar_salida_conversacional",
]
