"""Agente de Soporte (Integrante 2): validación E1, desviaciones E3 y tickets E4."""

from basecards.soporte.contexto import precargar_contexto
from basecards.soporte.enriquecer import enriquecer_hallazgo, enriquecer_hallazgos
from basecards.soporte.grafo import construir_grafo_soporte, correr_soporte
from basecards.soporte.grafo_diagnosticar import diagnosticar_hallazgo
from basecards.soporte.pipeline_e1 import ResultadoE1, validar_corte
from basecards.soporte.pipeline_e3 import ResultadoE3, comparar_curva_esperada, validar_corte_e1_e3
from basecards.soporte.pipeline_e4 import ResultadoE4, ejecutar_e4, validar_corte_e1_e4
from basecards.soporte.predicciones import cargar_predicciones
from basecards.soporte.tickets import BandejaTickets

__all__ = [
    "BandejaTickets",
    "ResultadoE1",
    "ResultadoE3",
    "ResultadoE4",
    "cargar_predicciones",
    "comparar_curva_esperada",
    "construir_grafo_soporte",
    "correr_soporte",
    "diagnosticar_hallazgo",
    "ejecutar_e4",
    "enriquecer_hallazgo",
    "enriquecer_hallazgos",
    "precargar_contexto",
    "validar_corte",
    "validar_corte_e1_e3",
    "validar_corte_e1_e4",
]
