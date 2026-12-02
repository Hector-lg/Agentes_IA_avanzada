"""Envoltorio seguro y lista de herramientas por agente (Manual §4.2.1, RC-01).

Cada grafo recibe solo su lista. ``herramienta_segura`` lee el ``RunContext``
del ``config``, llama ``policy.check`` y devuelve una salida acotada. El
esquema que ve el modelo es el de la función de negocio: ``user_id``,
``roles`` y ``area`` no entran.

Las funciones de cubo, tickets y archivos llegan en issues posteriores. Aquí
está el catálogo de nombres y el envoltorio que las va a proteger.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any, Literal

from langchain_core.runnables.config import ensure_config
from langchain_core.tools import FILTERED_ARGS, BaseTool
from langchain_core.tools.base import create_schema_from_function
from pydantic import PrivateAttr

from basecards.plataforma.auditoria import marcar_herramienta, registrar_llamada, soltar_herramienta
from basecards.plataforma.contexto import contexto_desde_config
from basecards.plataforma.policy import PROHIBIDAS, check

Efecto = Literal["lectura", "escritura", "generacion"]

#: Tope de lo que una herramienta devuelve al modelo. El resto se marca.
MAX_SALIDA_HERRAMIENTA = 4000
_MARCA_TRUNCADO = "\n[truncado]"
_CAMPOS_IDENTIDAD = ("user_id", "roles", "area")

_LECTURA_CUBO: tuple[str, ...] = (
    "cubo_describir_corte",
    "cubo_consultar",
    "cubo_metricas_cohorte",
    "cubo_curva_vintage",
)
_LECTURA_SOPORTE: tuple[str, ...] = (
    *_LECTURA_CUBO,
    "cubo_diff_cortes",
    "modelo_curva_esperada",
    "incidentes_buscar_similares",
    "docs_buscar",
    "reglas_explicar",
)
ESCRITURA_SOPORTE: tuple[str, ...] = (
    "ticket_crear",
    "ticket_comentar",
    "ticket_actualizar_campos",
    "notificar",
    "corte_dictaminar",
)
#: Lecturas HTTP. No entran en ``HERRAMIENTAS_COPILOTO``: el modelo no las llama.
LECTURA_HTTP: tuple[str, ...] = (
    "copiloto_sesiones_leer",
    "copiloto_preferencias_olvidar",
    "aprobaciones_leer",
    "auditoria_leer",
    "auditoria_verificar",
    "auditoria_exportar",
)
_COPILOTO: tuple[str, ...] = (
    *_LECTURA_CUBO,
    "modelo_curva_esperada",
    "modelo_comparar_estrategias",
    "docs_buscar",
    "reglas_explicar",
    "incidentes_buscar_similares",
    "draft_risk_memo",
    "recommend_action",
    *LECTURA_HTTP,
)
_PRESENTACIONES_LECTURA: tuple[str, ...] = (
    "skills_listar",
    "skills_leer",
    "paquete_validar",
    "metricas_calcular",
    "documento_verificar_cifras",
)
_PRESENTACIONES_GENERACION: tuple[str, ...] = (
    "graficas_generar",
    "pptx_ensamblar",
    "docx_ensamblar",
    "xlsx_ensamblar",
    "datos_exportar",
    "texto_renderizar",
    "documento_convertir",
    "documento_miniaturas",
    "skill_proponer_borrador",
    "run_python",
)

_BASE_POR_AGENTE: dict[str, tuple[str, ...]] = {
    "copiloto": _COPILOTO,
    "soporte": _LECTURA_SOPORTE + ESCRITURA_SOPORTE,
    "presentaciones": _PRESENTACIONES_LECTURA + _PRESENTACIONES_GENERACION,
    "tarea": (),
}


def _efectos_base() -> dict[str, Efecto]:
    efectos: dict[str, Efecto] = {}
    for nombre in (
        *_LECTURA_SOPORTE,
        *_COPILOTO,
        *_PRESENTACIONES_LECTURA,
    ):
        efectos[nombre] = "lectura"
    for nombre in ESCRITURA_SOPORTE:
        efectos[nombre] = "escritura"
    for nombre in _PRESENTACIONES_GENERACION:
        efectos[nombre] = "generacion"
    return efectos


_BASE_EFECTO: dict[str, Efecto] = _efectos_base()
_por_agente: dict[str, list[str]] = {
    agente: list(nombres) for agente, nombres in _BASE_POR_AGENTE.items()
}
_efecto: dict[str, Efecto] = dict(_BASE_EFECTO)


class HerramientaSegura(BaseTool):
    """Herramienta cuyo esquema es el de negocio y cuya ejecución pasa por ``check``."""

    efecto: str = "lectura"
    max_caracteres: int = MAX_SALIDA_HERRAMIENTA
    _funcion: Callable[..., Any] = PrivateAttr()

    def _run(self, *args: Any, **kwargs: Any) -> str:
        config = ensure_config()
        contexto = contexto_desde_config(config)
        token = marcar_herramienta()
        try:
            decision = check(contexto, self.name, dict(kwargs))
            if not decision.permitida:
                registrar_llamada(contexto, self.name, kwargs, decision.mensaje, decision)
                return decision.mensaje
            try:
                resultado = self._funcion(*args, **kwargs)
            except Exception as exc:
                registrar_llamada(contexto, self.name, kwargs, str(exc), decision)
                raise
            texto = acotar_salida(resultado, self.max_caracteres)
            registrar_llamada(contexto, self.name, kwargs, resultado, decision)
            return texto
        finally:
            soltar_herramienta(token)


def herramienta_segura(
    funcion: Callable[..., Any] | None = None,
    *,
    efecto: Efecto = "lectura",
    max_caracteres: int = MAX_SALIDA_HERRAMIENTA,
) -> Callable[[Callable[..., Any]], HerramientaSegura] | HerramientaSegura:
    """Envuelve una función. El modelo no ve ``user_id``, ``roles`` ni ``area``.

    Si ``check`` niega, la herramienta devuelve el mensaje. Si la función lanza,
    la excepción sigue su camino: el loop ReAct ya la convierte en aviso.
    En los tres casos queda una fila en la bitácora.
    """

    def decorar(fn: Callable[..., Any]) -> HerramientaSegura:
        nombre = fn.__name__
        descripcion = (fn.__doc__ or "").strip() or f"Herramienta {nombre}."
        esquema = create_schema_from_function(
            f"{nombre}_args",
            fn,
            filter_args=[*FILTERED_ARGS, *_CAMPOS_IDENTIDAD],
            include_injected=False,
        )
        herramienta = HerramientaSegura(
            name=nombre,
            description=descripcion,
            args_schema=esquema,
            efecto=efecto,
            max_caracteres=max_caracteres,
        )
        herramienta._funcion = fn
        return herramienta

    if funcion is not None:
        return decorar(funcion)
    return decorar


def herramientas_de(agente: str) -> tuple[str, ...]:
    """Nombres que el grafo de ese agente puede recibir. Copiloto: solo lectura."""
    return tuple(_por_agente.get(agente, ()))


def efecto_de(nombre: str) -> Efecto | None:
    """``lectura``, ``escritura`` o ``generacion``; ``None`` si el nombre no está registrado."""
    return _efecto.get(nombre)


def registrar_herramientas(
    agente: str,
    nombres: Sequence[str],
    *,
    efecto: Efecto = "lectura",
) -> None:
    """Suma nombres a la lista de un agente. ``tarea`` arranca vacía.

    Un nombre de ``PROHIBIDAS`` se rechaza aquí. ``check`` también lo niega
    si llegara a estar en la lista.
    """
    if agente not in _por_agente:
        raise ValueError(
            f"Agente desconocido: {agente}. Usa soporte, presentaciones, copiloto o tarea."
        )
    if efecto not in ("lectura", "escritura", "generacion"):
        raise ValueError(f"Efecto desconocido: {efecto}.")
    prohibidas = [nombre for nombre in nombres if nombre in PROHIBIDAS]
    if prohibidas:
        raise ValueError(
            "Esas herramientas están prohibidas para todos los agentes: "
            + ", ".join(prohibidas)
            + "."
        )
    for nombre in nombres:
        if nombre not in _por_agente[agente]:
            _por_agente[agente].append(nombre)
        _efecto[nombre] = efecto


def reiniciar_registro() -> None:
    """Devuelve las listas y los efectos al catálogo de este módulo."""
    _por_agente.clear()
    _por_agente.update({agente: list(nombres) for agente, nombres in _BASE_POR_AGENTE.items()})
    _efecto.clear()
    _efecto.update(_BASE_EFECTO)


def acotar_salida(resultado: Any, max_caracteres: int = MAX_SALIDA_HERRAMIENTA) -> str:
    """Texto que vuelve al modelo, recortado a ``max_caracteres`` con marca."""
    if isinstance(resultado, str):
        texto = resultado
    else:
        texto = json.dumps(resultado, ensure_ascii=False, default=str)
    if len(texto) <= max_caracteres:
        return texto
    if max_caracteres <= len(_MARCA_TRUNCADO):
        return _MARCA_TRUNCADO[:max_caracteres]
    return texto[: max_caracteres - len(_MARCA_TRUNCADO)] + _MARCA_TRUNCADO


__all__ = [
    "ESCRITURA_SOPORTE",
    "LECTURA_HTTP",
    "MAX_SALIDA_HERRAMIENTA",
    "Efecto",
    "HerramientaSegura",
    "acotar_salida",
    "efecto_de",
    "herramienta_segura",
    "herramientas_de",
    "registrar_herramientas",
    "reiniciar_registro",
]
