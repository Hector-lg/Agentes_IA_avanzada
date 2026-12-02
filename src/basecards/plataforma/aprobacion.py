"""Aprobación humana con ``interrupt()`` (RP-06, RNF-05, Manual §3.6.2).

``esperar_aprobacion`` solo arma el payload y pausa. No inserta en la cola,
no audita y no ejecuta la acción irreversible: LangGraph vuelve a correr el
nodo desde el principio al reanudar, así que cualquier escritura de ahí se
repetiría. La cola la llena ``encolar`` cuando quien invocó el grafo ve la
pausa. ``reanudar`` valida el rol con ``policy.check``, sigue con
``Command(resume=...)`` y deja la decisión en la bitácora.

La cola vive en memoria si no hay Postgres o si la tabla todavía no existe.
La UI de Streamlit no entra en este módulo.
"""

from __future__ import annotations

import copy
import json
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

import psycopg
from langchain_core.runnables import RunnableConfig
from langgraph.types import Command, interrupt
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from basecards.plataforma.auditoria import registrar
from basecards.plataforma.contexto import RunContext
from basecards.plataforma.policy import Decision, check

EstadoCola = Literal["pendiente", "aprobada", "rechazada"]
RutaAprobacion = Literal["aprobar", "terminar"]

DECISIONES: frozenset[str] = frozenset({"aprobar", "rechazar"})
_ESTADO_DE: dict[str, EstadoCola] = {"aprobar": "aprobada", "rechazar": "rechazada"}
_COLUMNAS = (
    "id",
    "thread_id",
    "agente",
    "rol_requerido",
    "payload",
    "estado",
    "resuelto_por",
    "resuelto_en",
    "creado_en",
    "comentarios",
)

_SQL_FILA = """
    id, thread_id, agente, rol_requerido, payload, estado,
    resuelto_por, resuelto_en, creado_en, comentarios
"""

_estado = threading.Lock()
_fallos_postgres: set[str] = set()
_grafos: dict[str, Any] = {}

Lector = Callable[[Mapping[str, Any]], Any]


class ErrorAprobacion(Exception):
    """La reanudación no pudo seguir. La API la traduce a un código HTTP."""


class AprobacionNoEncontrada(ErrorAprobacion):
    """No hay fila con ese id."""


class AprobacionYaResuelta(ErrorAprobacion):
    """La fila ya no está pendiente."""


class AprobacionNegada(ErrorAprobacion):
    """``policy.check`` no dejó reanudar. El veredicto ya está en la bitácora."""

    def __init__(self, decision: Decision) -> None:
        self.decision = decision
        super().__init__(decision.mensaje)


class AprobacionSinGrafo(ErrorAprobacion):
    """No hay un grafo compilado para el agente de la fila."""


class ColaMemoria:
    """Cola del proceso. Una pausa pendiente por ``thread_id``."""

    def __init__(self) -> None:
        self._candado = threading.Lock()
        self._filas: dict[str, dict[str, Any]] = {}

    def comprobar(self) -> None:
        """No hay tabla que comprobar."""

    def encolar(self, pausa: Mapping[str, Any]) -> dict[str, Any]:
        datos = _datos_pausa(pausa)
        with self._candado:
            previa = _pendiente_de(self._filas.values(), datos["thread_id"])
            if previa is not None:
                return copy.deepcopy(previa)
            fila = _fila_nueva(datos)
            self._filas[fila["id"]] = fila
            return copy.deepcopy(fila)

    def obtener(self, aprobacion_id: str) -> dict[str, Any] | None:
        with self._candado:
            fila = self._filas.get(aprobacion_id)
            return None if fila is None else copy.deepcopy(fila)

    def resolver(
        self,
        aprobacion_id: str,
        estado: str,
        quien: str,
        cuando: datetime,
        comentarios: str | None = None,
    ) -> dict[str, Any] | None:
        with self._candado:
            fila = self._filas.get(aprobacion_id)
            if fila is None or fila["estado"] != "pendiente":
                return None
            fila["estado"] = estado
            fila["resuelto_por"] = quien
            fila["resuelto_en"] = cuando
            fila["comentarios"] = comentarios
            return copy.deepcopy(fila)

    def listar(self) -> list[dict[str, Any]]:
        with self._candado:
            return [copy.deepcopy(fila) for fila in self._filas.values()]


class ColaPostgres:
    """Tabla ``aprobaciones_pendientes``. No es append-only: el estado cambia."""

    def __init__(self, url: str) -> None:
        self.url = _url_libpq(url)

    def _conectar(self) -> psycopg.Connection:
        return psycopg.connect(self.url, connect_timeout=2)

    def comprobar(self) -> None:
        with self._conectar() as conn:
            conn.execute(
                "SELECT creado_en, comentarios FROM aprobaciones_pendientes LIMIT 0"
            )

    def encolar(self, pausa: Mapping[str, Any]) -> dict[str, Any]:
        datos = _datos_pausa(pausa)
        with self._conectar() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"""
                    SELECT {_SQL_FILA}
                    FROM aprobaciones_pendientes
                    WHERE thread_id = %s AND estado = 'pendiente'
                    LIMIT 1
                    """,
                    (datos["thread_id"],),
                )
                previa = cur.fetchone()
                if previa is not None:
                    return _fila_desde_sql(previa)
                fila = _fila_nueva(datos)
                cur.execute(
                    """
                    INSERT INTO aprobaciones_pendientes (
                        id, thread_id, agente, rol_requerido, payload, estado,
                        creado_en, comentarios
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        fila["id"],
                        fila["thread_id"],
                        fila["agente"],
                        fila["rol_requerido"],
                        Jsonb(fila["payload"]),
                        fila["estado"],
                        fila["creado_en"],
                        fila["comentarios"],
                    ),
                )
            conn.commit()
        return fila

    def obtener(self, aprobacion_id: str) -> dict[str, Any] | None:
        with self._conectar() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                SELECT {_SQL_FILA}
                FROM aprobaciones_pendientes
                WHERE id = %s
                """,
                (aprobacion_id,),
            )
            fila = cur.fetchone()
        if fila is None:
            return None
        return _fila_desde_sql(fila)

    def resolver(
        self,
        aprobacion_id: str,
        estado: str,
        quien: str,
        cuando: datetime,
        comentarios: str | None = None,
    ) -> dict[str, Any] | None:
        with self._conectar() as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute(
                    f"""
                    UPDATE aprobaciones_pendientes
                    SET estado = %s, resuelto_por = %s, resuelto_en = %s, comentarios = %s
                    WHERE id = %s AND estado = 'pendiente'
                    RETURNING {_SQL_FILA}
                    """,
                    (estado, quien, cuando, comentarios, aprobacion_id),
                )
                fila = cur.fetchone()
            conn.commit()
        if fila is None:
            return None
        return _fila_desde_sql(fila)

    def listar(self) -> list[dict[str, Any]]:
        with self._conectar() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                f"""
                SELECT {_SQL_FILA}
                FROM aprobaciones_pendientes
                ORDER BY creado_en, id
                """
            )
            return [_fila_desde_sql(fila) for fila in cur.fetchall()]


_memoria = ColaMemoria()
_backend: ColaMemoria | ColaPostgres | None = None


def _url_libpq(url: str) -> str:
    """Quita el dialecto de SQLAlchemy. psycopg solo entiende ``postgresql://``."""
    for origen in ("postgresql+psycopg://", "postgres+psycopg://"):
        if url.startswith(origen):
            return "postgresql://" + url[len(origen) :]
    return url


def _backend_activo() -> ColaMemoria | ColaPostgres:
    with _estado:
        return _backend if _backend is not None else _memoria


def usar_backend(cola: ColaMemoria | ColaPostgres | None) -> None:
    """``None`` vuelve a la cola en memoria que ya estaba."""
    global _backend
    with _estado:
        _backend = cola


def usar_postgres(url: str, *, reintentar: bool = False) -> bool:
    """Cambia a la tabla si existe. Si no, la cola sigue en memoria.

    No imprime la URL: puede traer la contraseña. Un fallo queda recordado
    para no volver a esperar la conexión en cada arranque de las pruebas.
    """
    if not url:
        return False
    if not reintentar and url in _fallos_postgres:
        return False
    try:
        cola = ColaPostgres(url)
        cola.comprobar()
    except Exception:  # noqa: BLE001 - sin tabla o sin conexión se queda en memoria
        _fallos_postgres.add(url)
        return False
    usar_backend(cola)
    _fallos_postgres.discard(url)
    return True


def reiniciar_aprobaciones() -> None:
    """Vacía la cola en memoria, olvida Postgres y los grafos registrados."""
    global _memoria, _backend
    with _estado:
        _memoria = ColaMemoria()
        _backend = None
        _grafos.clear()


def registrar_grafo(agente: str, grafo: Any) -> None:
    """Deja el grafo compilado que ``reanudar`` usa para ese agente."""
    with _estado:
        _grafos[agente] = grafo


def grafo_de(agente: str) -> Any | None:
    """El grafo registrado, o ``None`` si esta etapa no lo cargó."""
    with _estado:
        return _grafos.get(agente)


def esperar_aprobacion(
    *,
    rol_requerido: str,
    agente: str,
    borrador_de: Lector | None = None,
    evidencia_de: Lector | None = None,
    motivo_de: Lector | None = None,
) -> Callable[[Mapping[str, Any], RunnableConfig], dict[str, Any]]:
    """Nodo sin efectos: payload, ``interrupt()`` y, al volver, la decisión.

    Lo que va antes de ``interrupt()`` corre otra vez al reanudar. Por eso
    este nodo no escribe la cola ni la bitácora. La acción irreversible es
    el nodo que el grafo pone después, y solo si la decisión fue aprobar.
    """
    leer_borrador = borrador_de or (lambda estado: estado.get("salida", estado.get("borrador")))
    leer_evidencia = evidencia_de or (lambda estado: estado.get("evidencia"))
    leer_motivo = motivo_de or (lambda estado: estado.get("motivo_cierre"))

    def nodo(estado: Mapping[str, Any], config: RunnableConfig) -> dict[str, Any]:
        configurable = _configurable(config)
        payload = {
            "thread_id": str(configurable.get("thread_id") or ""),
            "agente": agente,
            "rol_requerido": rol_requerido,
            "borrador": leer_borrador(estado),
            "evidencia": leer_evidencia(estado),
        }
        motivo = leer_motivo(estado)
        if isinstance(motivo, str) and motivo.strip():
            payload["motivo"] = motivo.strip()
        respuesta = interrupt(payload)
        if not isinstance(respuesta, dict):
            return {
                "decision_aprobacion": None,
                "error_aprobacion": "respuesta sin formato válido",
            }
        decision = respuesta.get("decision")
        if decision not in DECISIONES:
            return {
                "decision_aprobacion": None,
                "error_aprobacion": "decisión desconocida",
            }
        return {"decision_aprobacion": decision, "error_aprobacion": None}

    return nodo


def ruta_si_aprueba(estado: Mapping[str, Any]) -> RutaAprobacion:
    """``aprobar`` solo si la decisión fue esa y el nodo no dejó un error."""
    if estado.get("decision_aprobacion") == "aprobar" and not estado.get("error_aprobacion"):
        return "aprobar"
    return "terminar"


def pausa_de(resultado: Mapping[str, Any]) -> dict[str, Any] | None:
    """Valor de la primera interrupción, o ``None`` si el grafo no pausó."""
    interrupciones = resultado.get("__interrupt__") or []
    if not interrupciones:
        return None
    primera = interrupciones[0]
    valor = getattr(primera, "value", primera)
    if isinstance(valor, dict):
        return valor
    return None


def encolar(pausa: Mapping[str, Any]) -> dict[str, Any]:
    """Inserta la pausa. Si ese hilo ya tiene una pendiente, devuelve la misma."""
    return _backend_activo().encolar(pausa)


def obtener(aprobacion_id: str) -> dict[str, Any] | None:
    """La fila, o ``None`` si el id no está en la cola activa."""
    return _backend_activo().obtener(aprobacion_id)


def listar() -> list[dict[str, Any]]:
    """Copia de la cola activa."""
    return _backend_activo().listar()


def reanudar(
    aprobacion_id: str,
    decision: str,
    contexto: RunContext,
    *,
    grafo: Any | None = None,
    comentarios: str | None = None,
) -> dict[str, Any]:
    """Valida el rol, reanuda el hilo y registra la decisión.

    Si ``grafo`` no viene, usa el registrado para el agente de la fila.
    Una negación de ``policy.check`` no reanuda y no duplica la bitácora:
    ``check`` ya dejó esa fila. La decisión humana se registra solo si el
    grafo siguió.
    """
    if decision not in DECISIONES:
        raise ValueError("decisión desconocida")
    fila = obtener(aprobacion_id)
    if fila is None:
        raise AprobacionNoEncontrada(aprobacion_id)
    if fila["estado"] != "pendiente":
        raise AprobacionYaResuelta(aprobacion_id)
    veredicto = check(
        contexto,
        "resolver_aprobacion",
        {"rol_requerido": fila["rol_requerido"], "aprobacion_id": fila["id"]},
    )
    if not veredicto.permitida:
        raise AprobacionNegada(veredicto)
    compilado = grafo if grafo is not None else grafo_de(str(fila["agente"]))
    if compilado is None:
        raise AprobacionSinGrafo(str(fila["agente"]))
    config = {
        "configurable": {
            "thread_id": fila["thread_id"],
            "contexto": contexto.model_dump(mode="json"),
        }
    }
    resultado = compilado.invoke(
        Command(resume={"decision": decision, "aprobador_id": contexto.user_id}),
        config,
    )
    cuando = datetime.now(UTC)
    estado = _ESTADO_DE[decision]
    resuelta = _backend_activo().resolver(
        fila["id"], estado, contexto.user_id, cuando, comentarios
    )
    if resuelta is None:
        raise AprobacionYaResuelta(aprobacion_id)
    _registrar_decision(contexto, fila, decision, estado, comentarios)
    if isinstance(resultado, dict):
        return resultado
    return {"resultado": resultado}


def _registrar_decision(
    contexto: RunContext,
    fila: Mapping[str, Any],
    decision: str,
    estado: str,
    comentarios: str | None = None,
) -> None:
    """La fila de la decisión. Un fallo de la bitácora no deshace la reanudación."""
    try:
        registrar(
            {
                "run_id": str(contexto.run_id),
                "usuario": contexto.user_id,
                "agente": contexto.agente,
                "actuando_por": contexto.actuando_por,
                "herramienta": "resolver_aprobacion",
                "entrada": {
                    "aprobacion_id": fila["id"],
                    "decision": decision,
                    "rol_requerido": fila["rol_requerido"],
                    "thread_id": fila["thread_id"],
                    "comentarios": comentarios,
                },
                "salida": {"estado": estado},
                "decision": {
                    "permitida": True,
                    "codigo": "reanudada",
                    "mensaje": f"Decisión {decision} sobre la aprobación {fila['id']}.",
                },
            }
        )
    except Exception:  # noqa: BLE001 - la bitácora no deshace el grafo
        return


def _configurable(config: RunnableConfig | None) -> dict[str, Any]:
    if not config:
        return {}
    crudo = config.get("configurable") or {}
    if isinstance(crudo, dict):
        return crudo
    return {}


def _datos_pausa(pausa: Mapping[str, Any]) -> dict[str, Any]:
    thread_id = pausa.get("thread_id")
    agente = pausa.get("agente")
    rol = pausa.get("rol_requerido")
    if not isinstance(thread_id, str) or not thread_id.strip():
        raise ValueError("la pausa no trae thread_id")
    if not isinstance(agente, str) or not agente.strip():
        raise ValueError("la pausa no trae agente")
    if rol not in {"analista", "lider_riesgo"}:
        raise ValueError("rol_requerido inválido")
    return {
        "thread_id": thread_id,
        "agente": agente,
        "rol_requerido": rol,
        "payload": _payload_pausa(pausa, thread_id, agente, rol),
    }


def _payload_pausa(pausa: Mapping[str, Any], thread_id: str, agente: str, rol: str) -> dict[str, Any]:
    payload = {
        "borrador": pausa.get("borrador"),
        "evidencia": pausa.get("evidencia"),
        "rol_requerido": rol,
        "thread_id": thread_id,
        "agente": agente,
    }
    motivo = pausa.get("motivo")
    if isinstance(motivo, str) and motivo.strip():
        payload["motivo"] = motivo.strip()
    return payload


def _fila_nueva(datos: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(uuid4()),
        "thread_id": datos["thread_id"],
        "agente": datos["agente"],
        "rol_requerido": datos["rol_requerido"],
        "payload": copy.deepcopy(dict(datos["payload"])),
        "estado": "pendiente",
        "resuelto_por": None,
        "resuelto_en": None,
        "creado_en": datetime.now(UTC),
        "comentarios": None,
    }


def _pendiente_de(filas: Any, thread_id: str) -> dict[str, Any] | None:
    for fila in filas:
        if fila["estado"] == "pendiente" and fila["thread_id"] == thread_id:
            return fila
    return None


def _fila_desde_sql(fila: Mapping[str, Any]) -> dict[str, Any]:
    payload = fila["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    salida = {clave: fila.get(clave) for clave in _COLUMNAS}
    salida["payload"] = payload
    return salida


__all__ = [
    "DECISIONES",
    "AprobacionNegada",
    "AprobacionNoEncontrada",
    "AprobacionSinGrafo",
    "AprobacionYaResuelta",
    "ColaMemoria",
    "ColaPostgres",
    "ErrorAprobacion",
    "encolar",
    "esperar_aprobacion",
    "grafo_de",
    "listar",
    "obtener",
    "pausa_de",
    "reanudar",
    "registrar_grafo",
    "reiniciar_aprobaciones",
    "ruta_si_aprueba",
    "usar_backend",
    "usar_postgres",
]
