"""Política de permisos de cada herramienta (Manual §4.2.1, §7.3; RNF-02, RC-01).

``check`` mira rol, lista del agente, tabla de decisión, confianza y límites.
Un rechazo es un ``Decision`` con el motivo: no es una excepción. Cada
veredicto queda en un rastro en memoria. ``suscribir_bitacora`` sigue siendo
el gancho de oyentes. La bitácora append-only recibe el veredicto desde
``_anotar``, salvo cuando ``herramienta_segura`` ya va a registrar la llamada.

La tabla de tickets vive en código. ``registrar_regla`` deja que Integrante 2
la extienda: si la regla devuelve ``None``, sigue la tabla de este módulo.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from basecards.plataforma.config import obtener_settings
from basecards.plataforma.contexto import CUENTAS_SERVICIO, RunContext

#: Lo que ningún agente puede hacer, aunque alguien lo registre (PRD §7.1).
PROHIBIDAS: frozenset[str] = frozenset(
    {
        "cubo_escribir",
        "cubo_modificar",
        "modificar_cubo",
        "base_principal_leer",
        "ticket_cerrar",
        "ticket_borrar",
        "ticket_reasignar",
        "publicar",
        "publicar_archivo",
        "enviar_archivo",
        "archivo_publicar",
        "skill_aprobar",
        "skill_borrar",
        "skill_versionar",
        "instalar_paquete",
        "bash",
        "terminal",
    }
)

#: Escrituras de soporte que pasan por la tabla de decisión (Manual §7.3).
HERRAMIENTAS_TABLA: frozenset[str] = frozenset(
    {
        "ticket_crear",
        "ticket_comentar",
        "ticket_actualizar_campos",
        "notificar",
        "corte_dictaminar",
    }
)

TABLA_DECISION: dict[str, frozenset[str]] = {
    "Baja": frozenset({"ticket_crear", "ticket_comentar"}),
    "Media": frozenset({"ticket_crear", "ticket_comentar"}),
    "Alta": frozenset(
        {
            "ticket_crear",
            "ticket_comentar",
            "ticket_actualizar_campos",
            "notificar:dueno_datos",
        }
    ),
    "Critica": frozenset(
        {
            "ticket_crear",
            "ticket_comentar",
            "ticket_actualizar_campos",
            "notificar:dueno_datos",
            "notificar:lider_riesgo",
            "corte_dictaminar:no_apto",
        }
    ),
}

#: Con confianza bajo el umbral no se actualiza ni se escala (Manual §7.3).
ACCIONES_CONFIANZA_BAJA: frozenset[str] = frozenset({"ticket_crear", "marcar_revision_manual"})

_BUSQUEDA_CON_K = frozenset({"docs_buscar", "incidentes_buscar_similares"})
_K_MAX = 10
_SQL_PROHIBIDO = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "ATTACH",
    "COPY",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
)
_IDENTIDAD = frozenset({"user_id", "roles", "area"})
_ROLES_OPERATIVOS = frozenset({"analista", "dueno_datos", "lider_riesgo"})
_ROLES_HUMANOS = _ROLES_OPERATIVOS | {"admin", "auditor"}
#: Decidir una pausa no es una herramienta del modelo. ``check`` la resuelve
#: antes del catálogo del agente (issue 13).
HERRAMIENTA_APROBACION = "resolver_aprobacion"

#: Lecturas de la API. El catálogo las marca como lectura; aquí el rol se acota
#: más: un analista no lee la bitácora y un auditor no lista el chat.
_ROLES_LECTURA_HTTP: dict[str, frozenset[str]] = {
    "copiloto_sesiones_leer": frozenset({"analista", "dueno_datos", "lider_riesgo", "admin"}),
    "copiloto_preferencias_olvidar": frozenset(
        {"analista", "dueno_datos", "lider_riesgo", "admin"}
    ),
    "aprobaciones_leer": frozenset({"analista", "lider_riesgo", "auditor", "admin"}),
    "auditoria_leer": frozenset({"auditor", "admin"}),
    "auditoria_verificar": frozenset({"auditor", "admin"}),
    "auditoria_exportar": frozenset({"auditor"}),
}
ROLES_APROBACION = frozenset({"analista", "lider_riesgo"})
_DESTINOS_NOTIFICAR = frozenset({"dueno_datos", "lider_riesgo"})

ReglaDecision = Callable[[RunContext, str, dict[str, Any]], "Decision | None"]
OyenteBitacora = Callable[["EventoPolitica"], None]

_lock = threading.Lock()
_rastro: list[EventoPolitica] = []
_reglas: list[ReglaDecision] = []
_oyentes: list[OyenteBitacora] = []


class Decision(BaseModel):
    """Veredicto de ``check``. ``mensaje`` es lo que puede leer el modelo."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    permitida: bool
    mensaje: str = Field(min_length=1)
    codigo: str = Field(min_length=1)


class EventoPolitica(BaseModel):
    """Rastro de un veredicto. La bitácora append-only lo persiste después (issue 12)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str | None = None
    user_id: str | None = None
    agente: str | None = None
    actuando_por: str | None = None
    herramienta: str
    argumentos: dict[str, Any]
    permitida: bool
    codigo: str
    mensaje: str


def check(
    contexto: RunContext | None,
    herramienta: str,
    argumentos: dict[str, Any] | None = None,
) -> Decision:
    """Revisa si esa herramienta puede correr con este contexto y estos argumentos.

    Nunca lanza porque la política niegue: devuelve ``permitida=False`` y un
    mensaje que el modelo puede corregir. El veredicto queda en el rastro.
    """
    args = dict(argumentos or {})
    decision = _evaluar(contexto, herramienta, args)
    _anotar(contexto, herramienta, args, decision)
    return decision


def rastro() -> tuple[EventoPolitica, ...]:
    """Copia del rastro en memoria, de la llamada más vieja a la más nueva."""
    with _lock:
        return tuple(_rastro)


def suscribir_bitacora(oyente: OyenteBitacora) -> None:
    """Registra un oyente. El issue 12 engancha aquí ``registrar`` de la bitácora."""
    with _lock:
        _oyentes.append(oyente)


def registrar_regla(regla: ReglaDecision) -> None:
    """Agrega una regla de la tabla de decisión.

    Se consulta después de rol, identidad y límites. ``None`` deja seguir a la
    tabla por defecto; un ``Decision`` la reemplaza para esa llamada.
    """
    with _lock:
        _reglas.append(regla)


def reiniciar_politica() -> None:
    """Vacía rastro, reglas extra y oyentes. La tabla por defecto no cambia."""
    with _lock:
        _rastro.clear()
        _reglas.clear()
        _oyentes.clear()


def _evaluar(
    contexto: RunContext | None,
    herramienta: str,
    argumentos: dict[str, Any],
) -> Decision:
    if not isinstance(contexto, RunContext):
        return _negar(
            "contexto_ausente",
            f"No ejecuté {herramienta}: falta el RunContext de la ejecución. "
            "La identidad la pone la API en el contexto, no los argumentos.",
        )
    if herramienta == HERRAMIENTA_APROBACION:
        return _decidir_aprobacion(contexto, argumentos)
    if herramienta in PROHIBIDAS:
        return _negar(
            "prohibida",
            f"No ejecuté {herramienta}: ningún agente puede {_razon_prohibida(herramienta)}.",
        )
    if not _en_lista(contexto.agente, herramienta):
        return _negar("agente_sin_herramienta", _mensaje_agente(contexto, herramienta))
    efecto = _efecto(herramienta)
    if efecto is None:
        return _negar(
            "efecto_desconocido",
            f"No ejecuté {herramienta}: no tiene un efecto registrado "
            "(lectura, escritura o generación).",
        )
    rol = _revisar_rol(contexto, efecto, herramienta)
    if rol is not None:
        return rol
    if _IDENTIDAD & argumentos.keys():
        return _negar(
            "identidad_en_argumentos",
            f"No ejecuté {herramienta}: user_id, roles y area no son argumentos. "
            "La identidad viene del RunContext.",
        )
    limite = _revisar_limites(herramienta, argumentos)
    if limite is not None:
        return limite
    gancho = _aplicar_reglas(contexto, herramienta, argumentos)
    if gancho is not None:
        return gancho
    if herramienta in HERRAMIENTAS_TABLA:
        return _tabla(herramienta, argumentos)
    roles_http = _ROLES_LECTURA_HTTP.get(herramienta)
    if roles_http is not None and not (set(contexto.roles) & roles_http):
        detalle = ", ".join(contexto.roles) or "sin rol"
        return _negar(
            "rol_insuficiente",
            f"No ejecuté {herramienta}: el rol ({detalle}) no puede usarla.",
        )
    return _permitir()


def _decidir_aprobacion(contexto: RunContext, argumentos: dict[str, Any]) -> Decision:
    """Solo el rol que pide la fila puede reanudar. No mira el catálogo del agente."""
    rol = argumentos.get("rol_requerido")
    if not isinstance(rol, str) or rol not in ROLES_APROBACION:
        return _negar(
            "rol_insuficiente",
            "No reanudé la aprobación: el rol requerido no es analista ni lider_riesgo.",
        )
    if rol not in contexto.roles:
        detalle = ", ".join(contexto.roles) or "sin rol"
        return _negar(
            "rol_insuficiente",
            f"No reanudé la aprobación: hace falta el rol {rol} y quien decide tiene {detalle}.",
        )
    return _permitir()


def _negar(codigo: str, mensaje: str) -> Decision:
    return Decision(permitida=False, mensaje=mensaje, codigo=codigo)


def _permitir() -> Decision:
    return Decision(permitida=True, mensaje="Permitida.", codigo="permitida")


def _en_lista(agente: str, herramienta: str) -> bool:
    # Import tardío: herramientas.py importa check al cargar el módulo.
    from basecards.plataforma.herramientas import herramientas_de

    return herramienta in herramientas_de(agente)


def _efecto(herramienta: str) -> str | None:
    from basecards.plataforma.herramientas import efecto_de

    return efecto_de(herramienta)


def _revisar_rol(contexto: RunContext, efecto: str, herramienta: str) -> Decision | None:
    """``None`` si el rol alcanza. La cuenta de servicio no pisa a un humano."""
    roles = set(contexto.roles)
    cuenta = CUENTAS_SERVICIO.get(contexto.agente, "")
    humanos = roles & _ROLES_HUMANOS
    if not humanos and (cuenta in roles or (not roles and contexto.actuando_por == cuenta)):
        return None
    if roles & _ROLES_OPERATIVOS:
        return None
    if "admin" in roles and efecto != "escritura":
        return None
    if "auditor" in roles and efecto == "lectura":
        return None
    detalle = ", ".join(contexto.roles) or "sin rol"
    return _negar(
        "rol_insuficiente",
        f"No ejecuté {herramienta}: el rol ({detalle}) no puede usarla.",
    )


def _revisar_limites(herramienta: str, argumentos: dict[str, Any]) -> Decision | None:
    if herramienta in _BUSQUEDA_CON_K and "k" in argumentos:
        k = argumentos["k"]
        if isinstance(k, bool) or not isinstance(k, (int, float)):
            return _negar(
                "limite",
                f"No ejecuté {herramienta}: k tiene que ser un entero. El máximo es {_K_MAX}.",
            )
        if k > _K_MAX:
            return _negar(
                "limite",
                f"No ejecuté {herramienta}: k={k} supera el máximo de {_K_MAX}.",
            )
    if herramienta == "cubo_consultar":
        sql = argumentos.get("sql")
        if not isinstance(sql, str) or not sql.strip():
            return _negar(
                "limite",
                "No ejecuté cubo_consultar: falta un SQL de una sola sentencia SELECT.",
            )
        prohibida = _sql_no_select(sql)
        if prohibida is not None:
            return _negar(
                "limite",
                "No ejecuté cubo_consultar: solo se acepta un SELECT de lectura. "
                f"La consulta incluye {prohibida}.",
            )
    return None


def _sql_no_select(sql: str) -> str | None:
    """Palabra que saca la consulta de un SELECT, o ``None`` si es de lectura."""
    sin_cadenas = re.sub(r"'(?:''|[^'])*'", "''", sql)
    sin_comentarios = re.sub(r"--.*?$", " ", sin_cadenas, flags=re.MULTILINE)
    sin_comentarios = re.sub(r"/\*.*?\*/", " ", sin_comentarios, flags=re.DOTALL)
    partes = [parte.strip() for parte in sin_comentarios.split(";") if parte.strip()]
    if len(partes) != 1:
        return "varias sentencias" if partes else "una consulta vacía"
    sentencia = partes[0].lstrip("(").strip()
    cabeza = sentencia.split(None, 1)[0].upper() if sentencia else ""
    if cabeza not in {"SELECT", "WITH"}:
        return cabeza or "una consulta vacía"
    for palabra in _SQL_PROHIBIDO:
        if re.search(rf"\b{palabra}\b", sentencia, flags=re.IGNORECASE):
            return palabra
    return None


def _aplicar_reglas(
    contexto: RunContext,
    herramienta: str,
    argumentos: dict[str, Any],
) -> Decision | None:
    with _lock:
        reglas = list(_reglas)
    for regla in reglas:
        veredicto = regla(contexto, herramienta, argumentos)
        if veredicto is None:
            continue
        if isinstance(veredicto, Decision):
            return veredicto
        return _negar(
            "regla_invalida",
            f"No ejecuté {herramienta}: una regla de política devolvió un veredicto inválido.",
        )
    return None


def _tabla(herramienta: str, argumentos: dict[str, Any]) -> Decision:
    accion = _accion(herramienta, argumentos)
    if isinstance(accion, Decision):
        return accion
    confianza = _leer_confianza(argumentos.get("confianza"))
    if confianza is None:
        return _negar(
            "argumento_invalido",
            f"No ejecuté {herramienta}: falta confianza (número entre 0 y 1) "
            "para aplicar la tabla de decisión.",
        )
    umbral = float(obtener_settings().confianza_min)
    if confianza < umbral:
        if accion in ACCIONES_CONFIANZA_BAJA:
            return _permitir()
        return _negar(
            "confianza_baja",
            f"No ejecuté {herramienta}: la confianza {confianza} está bajo el mínimo "
            f"{umbral}. Con confianza baja solo se permite ticket_crear.",
        )
    prioridad = _normalizar_prioridad(argumentos.get("prioridad"))
    if prioridad is None:
        return _negar(
            "argumento_invalido",
            f"No ejecuté {herramienta}: falta prioridad (Baja, Media, Alta o Crítica) "
            "para aplicar la tabla de decisión.",
        )
    if accion in TABLA_DECISION[prioridad]:
        return _permitir()
    permitidas = ", ".join(sorted(TABLA_DECISION[prioridad]))
    return _negar(
        "tabla_decision",
        f"No ejecuté {herramienta}: la prioridad {prioridad} no autoriza {accion}. "
        f"Con esa prioridad se permite: {permitidas}.",
    )


def _accion(herramienta: str, argumentos: dict[str, Any]) -> Decision | str:
    if herramienta == "notificar":
        destino = argumentos.get("destino")
        if destino not in _DESTINOS_NOTIFICAR:
            validos = ", ".join(sorted(_DESTINOS_NOTIFICAR))
            return _negar(
                "argumento_invalido",
                f"No ejecuté notificar: destino tiene que ser uno de: {validos}.",
            )
        return f"notificar:{destino}"
    if herramienta == "corte_dictaminar":
        if _normalizar_dictamen(argumentos.get("dictamen")) == "no_apto":
            return "corte_dictaminar:no_apto"
        return _negar(
            "tabla_decision",
            "No ejecuté corte_dictaminar: la tabla solo autoriza el dictamen no_apto, "
            "y solo con prioridad Crítica.",
        )
    return herramienta


def _leer_confianza(valor: Any) -> float | None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        return None
    return float(valor)


def _normalizar_prioridad(valor: Any) -> str | None:
    if not isinstance(valor, str):
        return None
    plano = "".join(
        char for char in unicodedata.normalize("NFD", valor) if unicodedata.category(char) != "Mn"
    )
    return {
        "baja": "Baja",
        "media": "Media",
        "alta": "Alta",
        "critica": "Critica",
    }.get(plano.strip().lower())


def _normalizar_dictamen(valor: Any) -> str:
    if not isinstance(valor, str):
        return ""
    return valor.strip().lower().replace("-", "_").replace(" ", "_")


def _razon_prohibida(nombre: str) -> str:
    if nombre in {"cubo_escribir", "cubo_modificar", "modificar_cubo"}:
        return "modificar el cubo"
    if nombre == "base_principal_leer":
        return "leer la base principal del banco"
    if nombre in {"ticket_cerrar", "ticket_borrar", "ticket_reasignar"}:
        return "cerrar, borrar o reasignar tickets"
    if nombre in {"publicar", "publicar_archivo", "enviar_archivo", "archivo_publicar"}:
        return "publicar o enviar archivos sin aprobación"
    if nombre in {"skill_aprobar", "skill_borrar", "skill_versionar"}:
        return "aprobar, versionar o borrar skills"
    if nombre == "instalar_paquete":
        return "instalar paquetes"
    if nombre in {"bash", "terminal"}:
        return "usar una terminal libre"
    return "hacer esa acción"


def _mensaje_agente(contexto: RunContext, herramienta: str) -> str:
    if contexto.agente == "copiloto":
        return (
            f"No ejecuté {herramienta}: el Copiloto solo tiene herramientas de lectura "
            "y esta no está en su lista."
        )
    return (
        f"No ejecuté {herramienta}: el agente {contexto.agente} no tiene esa herramienta "
        "en su lista."
    )


def _anotar(
    contexto: RunContext | None,
    herramienta: str,
    argumentos: dict[str, Any],
    decision: Decision,
) -> None:
    evento = EventoPolitica(
        run_id=str(contexto.run_id) if isinstance(contexto, RunContext) else None,
        user_id=contexto.user_id if isinstance(contexto, RunContext) else None,
        agente=contexto.agente if isinstance(contexto, RunContext) else None,
        actuando_por=contexto.actuando_por if isinstance(contexto, RunContext) else None,
        herramienta=herramienta,
        argumentos=_resumir(argumentos),
        permitida=decision.permitida,
        codigo=decision.codigo,
        mensaje=decision.mensaje,
    )
    with _lock:
        _rastro.append(evento)
        oyentes = list(_oyentes)
    for oyente in oyentes:
        oyente(evento)
    from basecards.plataforma.auditoria import anotar_decision

    anotar_decision(evento, argumentos)


def _resumir(argumentos: dict[str, Any]) -> dict[str, Any]:
    resumen: dict[str, Any] = {}
    for clave, valor in argumentos.items():
        if isinstance(valor, str) and len(valor) > 200:
            resumen[clave] = valor[:197] + "..."
        else:
            resumen[clave] = valor
    return resumen


__all__ = [
    "ACCIONES_CONFIANZA_BAJA",
    "HERRAMIENTAS_TABLA",
    "HERRAMIENTA_APROBACION",
    "PROHIBIDAS",
    "ROLES_APROBACION",
    "TABLA_DECISION",
    "Decision",
    "EventoPolitica",
    "OyenteBitacora",
    "ReglaDecision",
    "check",
    "rastro",
    "registrar_regla",
    "reiniciar_politica",
    "suscribir_bitacora",
]
