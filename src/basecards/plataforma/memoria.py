"""Checkpoints y memoria de usuario en Postgres (Manual §4.5, RP-02, RP-04).

``PostgresSaver`` guarda el estado del grafo en el esquema ``agente``, un hilo
por ``thread_id``. ``PostgresStore`` guarda preferencias en el namespace
``("usuarios", user_id, "preferencias")``. El modelo no lee estas tablas:
quien arma el prompt pide solo el hilo y el namespace del ``RunContext``.

La conexión queda abierta. Quien llama cierra ``.conn`` cuando termina.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.store.base import BaseStore
from langgraph.store.postgres import PostgresStore
from psycopg import Connection, sql
from psycopg.rows import dict_row

from basecards.plataforma.config import Settings, obtener_settings

#: Días que un hilo vive en las tablas de trabajo. Después se archiva.
DIAS_RETENCION_CHECKPOINTS = 30

#: Tablas que crea ``PostgresSaver.setup()`` (langgraph-checkpoint-postgres 3.2.0).
_TABLAS_CHECKPOINT = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")

_PAGINA_OLVIDO = 100


def url_libpq(url: str) -> str:
    """Quita el dialecto de SQLAlchemy. psycopg solo entiende ``postgresql://``."""
    for origen in ("postgresql+psycopg://", "postgres+psycopg://"):
        if url.startswith(origen):
            return "postgresql://" + url[len(origen) :]
    return url


def namespace_sesiones(user_id: str) -> tuple[str, str, str]:
    """Namespace del índice de conversaciones del Copiloto. No incluye a los demás.

    Misma regla que las preferencias: ``user_id`` no puede traer ``.``.
    """
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("user_id vacío")
    if "." in user_id:
        raise ValueError("user_id no puede contener '.'")
    return ("usuarios", user_id, "sesiones")


def namespace_preferencias(user_id: str) -> tuple[str, str, str]:
    """Namespace de las preferencias de un usuario. No incluye a los demás.

    El store separa las etiquetas con ``.``, así que ``user_id`` no puede
    traer ese carácter: si no, el olvido de uno alcanzaría a otro.
    """
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("user_id vacío")
    if "." in user_id:
        raise ValueError("user_id no puede contener '.'")
    return ("usuarios", user_id, "preferencias")


def crear_checkpointer(settings: Settings | None = None) -> PostgresSaver:
    """Abre ``PostgresSaver`` con ``AGENT_DB_URL`` y corre ``setup()``.

    ``setup()`` es idempotente: la segunda llamada no vuelve a migrar.
    Las tablas quedan en el esquema ``agente``, del que ``bc_agente`` es dueño.
    """
    conexion = _conectar(settings)
    try:
        saver = PostgresSaver(conexion)
        saver.setup()
    except Exception:
        conexion.close()
        raise
    return saver


def crear_store(settings: Settings | None = None) -> PostgresStore:
    """Abre ``PostgresStore`` con ``AGENT_DB_URL`` y corre ``setup()``.

    Sin índice vectorial: las preferencias se leen por namespace, no por
    similitud. ``setup()`` se puede llamar otra vez.
    """
    conexion = _conectar(settings)
    try:
        store = PostgresStore(conexion)
        store.setup()
    except Exception:
        conexion.close()
        raise
    return store


def olvidar_preferencias(user_id: str, store: BaseStore) -> int:
    """Borra el namespace de preferencias de ``user_id`` y devuelve cuántas claves quitó.

    Otro usuario, aunque comparta el prefijo ``usuarios``, no se toca.
    """
    namespace = namespace_preferencias(user_id)
    borradas = 0
    vistas: set[str] = set()
    while True:
        pagina = store.search(namespace, limit=_PAGINA_OLVIDO)
        if not pagina:
            return borradas
        for item in pagina:
            if item.key in vistas:
                raise RuntimeError(f"no se pudo borrar la preferencia {item.key!r}")
            vistas.add(item.key)
            store.delete(namespace, item.key)
            borradas += 1


def corte_retencion(ahora: datetime, dias: int = DIAS_RETENCION_CHECKPOINTS) -> datetime:
    """Instante a partir del cual un hilo ya cumplió la retención."""
    _exigir_dias(dias)
    return _en_utc(ahora) - timedelta(days=dias)


def hilo_vencido(
    ultimo_ts: datetime,
    ahora: datetime,
    dias: int = DIAS_RETENCION_CHECKPOINTS,
) -> bool:
    """Un hilo se archiva cuando su último checkpoint tiene al menos ``dias``.

    29 días se queda. 30 días, justo en el corte, se archiva.
    """
    return _en_utc(ultimo_ts) <= corte_retencion(ahora, dias)


def archivar_checkpoints(
    conexion: Connection[Any],
    *,
    dias: int = DIAS_RETENCION_CHECKPOINTS,
    ahora: datetime | None = None,
) -> int:
    """Copia a ``*_archivo`` los hilos vencidos y los quita de las tablas vivas.

    El job que llame esto cada noche llega después. Aquí solo está la política.
    Devuelve cuántos hilos movió. No borra el archivo.
    """
    momento = datetime.now(UTC) if ahora is None else ahora
    corte = corte_retencion(momento, dias)
    with conexion.transaction(), conexion.cursor() as cur:
        cur.execute(
            """
                SELECT thread_id
                FROM checkpoints
                WHERE checkpoint ? 'ts'
                GROUP BY thread_id
                HAVING max((checkpoint->>'ts')::timestamptz) <= %s
                """,
            (corte,),
        )
        hilos = [_campo(fila, "thread_id") for fila in cur.fetchall()]
        if not hilos:
            return 0
        for origen in _TABLAS_CHECKPOINT:
            destino = f"{origen}_archivo"
            cur.execute(
                sql.SQL("CREATE TABLE IF NOT EXISTS {} (LIKE {} INCLUDING ALL)").format(
                    sql.Identifier(destino),
                    sql.Identifier(origen),
                )
            )
            cur.execute(
                sql.SQL(
                    "INSERT INTO {} SELECT * FROM {} "
                    "WHERE thread_id = ANY(%s) ON CONFLICT DO NOTHING"
                ).format(sql.Identifier(destino), sql.Identifier(origen)),
                (hilos,),
            )
            cur.execute(
                sql.SQL("DELETE FROM {} WHERE thread_id = ANY(%s)").format(sql.Identifier(origen)),
                (hilos,),
            )
    return len(hilos)


def _conectar(settings: Settings | None) -> Connection[dict[str, Any]]:
    settings = settings or obtener_settings()
    conexion = Connection.connect(
        url_libpq(settings.agent_db_url),
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
    )
    conexion.execute("SET search_path TO agente")
    return conexion


def _exigir_dias(dias: int) -> None:
    if dias < 1:
        raise ValueError("dias debe ser >= 1")


def _en_utc(momento: datetime) -> datetime:
    if momento.tzinfo is None:
        return momento.replace(tzinfo=UTC)
    return momento.astimezone(UTC)


def _campo(fila: Any, clave: str) -> Any:
    if isinstance(fila, dict):
        return fila[clave]
    return fila[0]


__all__ = [
    "DIAS_RETENCION_CHECKPOINTS",
    "archivar_checkpoints",
    "corte_retencion",
    "crear_checkpointer",
    "crear_store",
    "hilo_vencido",
    "namespace_preferencias",
    "namespace_sesiones",
    "olvidar_preferencias",
    "url_libpq",
]
