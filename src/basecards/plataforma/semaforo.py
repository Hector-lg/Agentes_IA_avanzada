"""Semáforo global del LLM (RP-01, Manual §4.11).

A la vez solo hay ``LLM_MAX_CONCURRENCY`` llamadas, el mismo número que
``OLLAMA_NUM_PARALLEL``. El resto espera en cola. La prioridad, de mayor a
menor, es crítico, ticket, presentación, copiloto y tarea en segundo plano.
Dentro de la misma prioridad se atiende en orden de llegada.

Redis guarda el contador y la cola para que varios procesos compartan el tope.
Si Redis no responde, el proceso usa la misma cola en memoria: el tope queda
por proceso y la API no se cae. No hay Lua: el candado y el sorted set se
pueden repetir en memoria y en un Redis de prueba.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Protocol

import structlog

log = structlog.get_logger(__name__)

#: Espera máxima para entrar al slot. 90 s es el tope de un diagnóstico (RNF-06).
ESPERA_SLOT_S = 90.0
#: Pausa entre intentos mientras la cola no nos toca.
_PAUSA_S = 0.02
_PREFIJO = "bc:llm"

#: Menor número, antes se atiende.
PRIORIDAD: dict[str, int] = {
    "critico": 0,
    "ticket": 1,
    "presentacion": 2,
    "copiloto": 3,
    "segundo_plano": 4,
}
_ALIAS = {
    "critico": "critico",
    "crítico": "critico",
    "ticket": "ticket",
    "presentacion": "presentacion",
    "presentación": "presentacion",
    "copiloto": "copiloto",
    "segundo_plano": "segundo_plano",
    "segundo plano": "segundo_plano",
    "tarea": "segundo_plano",
    "fondo": "segundo_plano",
}

_dentro: ContextVar[bool] = ContextVar("bc_llm_slot", default=False)
_estado = threading.Lock()
_instancia: Semaforo | None = None
_aviso_memoria = False


class SemaforoTimeout(TimeoutError):
    """La espera del slot se agotó. No quedó un lugar ocupado ni un waiter en la cola."""

    def __init__(self, mensaje: str) -> None:
        super().__init__(mensaje)
        self.codigo = "LLM_SEMAFORO_TIMEOUT"


class BackendSemaforo(Protocol):
    """Lo que el bucle de espera necesita: intentar, soltar y salir de la cola."""

    tope: int
    max_activos: int

    def intentar(self, token: str, prioridad: str) -> bool: ...

    def liberar(self, token: str) -> None: ...

    def salir_cola(self, token: str) -> None: ...

    @property
    def activos(self) -> int: ...

    @property
    def en_espera(self) -> int: ...


def normalizar_prioridad(prioridad: str) -> str:
    """Nombre canónico. Un valor desconocido no entra a la cola."""
    canonica = _ALIAS.get(prioridad.strip().lower())
    if canonica is None:
        conocidas = ", ".join(PRIORIDAD)
        raise ValueError(f"Prioridad desconocida: {prioridad!r}. Usa {conocidas}.")
    return canonica


class Semaforo:
    """Bucle de espera. El backend decide quién entra."""

    def __init__(self, backend: BackendSemaforo) -> None:
        self._backend = backend

    @property
    def tope(self) -> int:
        return self._backend.tope

    @property
    def activos(self) -> int:
        return self._backend.activos

    @property
    def en_espera(self) -> int:
        return self._backend.en_espera

    @property
    def max_activos(self) -> int:
        return self._backend.max_activos

    def adquirir(self, prioridad: str, timeout: float = ESPERA_SLOT_S) -> str:
        """Ocupa un slot o lanza ``SemaforoTimeout`` sin dejar al waiter en la cola."""
        nombre = normalizar_prioridad(prioridad)
        if timeout < 0:
            raise ValueError("El timeout del semáforo no puede ser negativo.")
        token = uuid.uuid4().hex
        limite = time.monotonic() + timeout
        while True:
            if self._backend.intentar(token, nombre):
                return token
            if time.monotonic() >= limite:
                self._backend.salir_cola(token)
                raise SemaforoTimeout(f"No hubo slot de LLM en {timeout} s (prioridad {nombre}).")
            time.sleep(min(_PAUSA_S, max(0.0, limite - time.monotonic())))

    def liberar(self, token: str) -> None:
        """Devuelve el slot. Si el token no lo tenía, solo lo quita de la cola."""
        self._backend.liberar(token)


class _ColaMemoria:
    """Contador y cola del proceso. El candado es un ``threading.Lock``."""

    def __init__(self, tope: int) -> None:
        if tope < 1:
            raise ValueError("LLM_MAX_CONCURRENCY debe ser al menos 1.")
        self.tope = tope
        self.max_activos = 0
        self._lock = threading.Lock()
        self._activos = 0
        self._seq = 0
        self._cola: list[tuple[int, int, str]] = []
        self._tenencias: set[str] = set()

    @property
    def activos(self) -> int:
        with self._lock:
            return self._activos

    @property
    def en_espera(self) -> int:
        with self._lock:
            return len(self._cola)

    def intentar(self, token: str, prioridad: str) -> bool:
        orden = PRIORIDAD[prioridad]
        with self._lock:
            if token not in self._tenencias and all(item[2] != token for item in self._cola):
                self._seq += 1
                self._cola.append((orden, self._seq, token))
                self._cola.sort()
            if self._activos < self.tope and self._cola and self._cola[0][2] == token:
                self._cola.pop(0)
                self._activos += 1
                self._tenencias.add(token)
                self.max_activos = max(self.max_activos, self._activos)
                return True
            return False

    def liberar(self, token: str) -> None:
        with self._lock:
            if token in self._tenencias:
                self._tenencias.remove(token)
                self._activos -= 1
            self._cola = [item for item in self._cola if item[2] != token]

    def salir_cola(self, token: str) -> None:
        with self._lock:
            if token not in self._tenencias:
                self._cola = [item for item in self._cola if item[2] != token]


class _ColaRedis:
    """La misma cola en Redis: candado ``SET NX``, contador y sorted set."""

    def __init__(self, cliente: Any, tope: int, *, prefijo: str = _PREFIJO) -> None:
        if tope < 1:
            raise ValueError("LLM_MAX_CONCURRENCY debe ser al menos 1.")
        self.tope = tope
        self.max_activos = 0
        self._redis = cliente
        self._lock = f"{prefijo}:lock"
        self._activos = f"{prefijo}:activos"
        self._cola = f"{prefijo}:cola"
        self._seq = f"{prefijo}:seq"
        self._tenencias = f"{prefijo}:tenencias"
        self._vistos_lock = threading.Lock()

    @property
    def activos(self) -> int:
        return int(self._redis.get(self._activos) or 0)

    @property
    def en_espera(self) -> int:
        return int(self._redis.zcard(self._cola) or 0)

    @contextmanager
    def _candado(self) -> Iterator[None]:
        token = uuid.uuid4().hex
        limite = time.monotonic() + 2
        while time.monotonic() < limite:
            if self._redis.set(self._lock, token, nx=True, px=2000):
                try:
                    yield
                finally:
                    if self._redis.get(self._lock) == token:
                        self._redis.delete(self._lock)
                return
            time.sleep(0.005)
        raise SemaforoTimeout("No se pudo tomar el candado del semáforo en Redis.")

    def intentar(self, token: str, prioridad: str) -> bool:
        with self._candado():
            if self._redis.zscore(self._cola, token) is None and not self._redis.sismember(
                self._tenencias, token
            ):
                seq = int(self._redis.incr(self._seq))
                puntaje = PRIORIDAD[prioridad] * 10**12 + seq
                self._redis.zadd(self._cola, {token: puntaje})
            activos = int(self._redis.get(self._activos) or 0)
            cabeza = self._redis.zrange(self._cola, 0, 0)
            if activos < self.tope and cabeza and cabeza[0] == token:
                self._redis.zrem(self._cola, token)
                nuevo = int(self._redis.incr(self._activos))
                self._redis.sadd(self._tenencias, token)
                with self._vistos_lock:
                    self.max_activos = max(self.max_activos, nuevo)
                return True
            return False

    def liberar(self, token: str) -> None:
        with self._candado():
            if self._redis.srem(self._tenencias, token):
                activos = int(self._redis.decr(self._activos))
                if activos < 0:
                    self._redis.set(self._activos, 0)
            self._redis.zrem(self._cola, token)

    def salir_cola(self, token: str) -> None:
        with self._candado():
            if not self._redis.sismember(self._tenencias, token):
                self._redis.zrem(self._cola, token)


def semaforo_en_memoria(tope: int) -> Semaforo:
    """Cola solo de este proceso. La usan las pruebas y el respaldo sin Redis."""
    return Semaforo(_ColaMemoria(tope))


def semaforo_en_redis(cliente: Any, tope: int, *, prefijo: str = _PREFIJO) -> Semaforo:
    """Cola compartida. ``cliente`` es un ``redis.Redis`` o un doble con los mismos métodos."""
    return Semaforo(_ColaRedis(cliente, tope, prefijo=prefijo))


def obtener_semaforo(settings: Any | None = None) -> Semaforo:
    """El de Redis si responde al ping; si no, el de memoria. Se recuerda el primero."""
    global _instancia, _aviso_memoria
    if _instancia is not None:
        return _instancia
    with _estado:
        if _instancia is not None:
            return _instancia
        if settings is None:
            from basecards.plataforma.config import obtener_settings

            settings = obtener_settings()
        tope = int(settings.llm_max_concurrency or 1)
        try:
            import redis

            cliente = redis.Redis.from_url(
                settings.redis_url,
                socket_connect_timeout=0.3,
                socket_timeout=1.0,
                decode_responses=True,
            )
            cliente.ping()
        except Exception as exc:  # noqa: BLE001 - sin Redis el proceso sigue con tope local
            if not _aviso_memoria:
                _aviso_memoria = True
                log.warning("semaforo_en_memoria", error=type(exc).__name__)
            _instancia = semaforo_en_memoria(tope)
            return _instancia
        _instancia = semaforo_en_redis(cliente, tope)
        return _instancia


def reiniciar_semaforo(semaforo: Semaforo | None = None) -> None:
    """Olvida el semáforo recordado. Las pruebas pasan el suyo a ``slot``."""
    global _instancia, _aviso_memoria
    with _estado:
        _instancia = semaforo
        _aviso_memoria = False


@contextmanager
def slot(
    prioridad: str = "segundo_plano",
    timeout: float = ESPERA_SLOT_S,
    semaforo: Semaforo | None = None,
) -> Iterator[bool]:
    """Ocupa un slot y lo suelta en ``finally``, también si la llamada lanza.

    Devuelve ``True`` si este marco tomó el slot. Una llamada anidada (``stream``
    que termina en ``invoke``) no toma otro: devuelve ``False``.
    """
    if _dentro.get():
        yield False
        return
    sem = semaforo or obtener_semaforo()
    token = sem.adquirir(prioridad, timeout)
    marca = _dentro.set(True)
    try:
        yield True
    finally:
        _dentro.reset(marca)
        sem.liberar(token)


__all__ = [
    "ESPERA_SLOT_S",
    "PRIORIDAD",
    "Semaforo",
    "SemaforoTimeout",
    "normalizar_prioridad",
    "obtener_semaforo",
    "reiniciar_semaforo",
    "semaforo_en_memoria",
    "semaforo_en_redis",
    "slot",
]
