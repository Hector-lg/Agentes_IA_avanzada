"""Semáforo del LLM: tope, prioridad, timeout y liberación (issue 14).

La cola en memoria y un Redis falso cubren lo mismo. El Redis del compose,
si responde, corre un caso corto marcado como integración.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from typing import Any

import pytest

from basecards.plataforma.semaforo import (
    Semaforo,
    SemaforoTimeout,
    semaforo_en_memoria,
    semaforo_en_redis,
    slot,
)


class _RedisFalso:
    """Los comandos que usa la cola. Sirve para no depender de un Redis real."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._kv: dict[str, Any] = {}
        self._z: dict[str, dict[str, float]] = {}
        self._sets: dict[str, set[str]] = {}

    def ping(self) -> bool:
        return True

    def set(self, key: str, value: str, nx: bool = False, px: int | None = None) -> bool | None:
        del px
        with self._lock:
            if nx and key in self._kv:
                return None
            self._kv[key] = value
            return True

    def get(self, key: str) -> Any:
        with self._lock:
            return self._kv.get(key)

    def delete(self, key: str) -> int:
        with self._lock:
            return 1 if self._kv.pop(key, None) is not None else 0

    def incr(self, key: str) -> int:
        with self._lock:
            self._kv[key] = int(self._kv.get(key) or 0) + 1
            return int(self._kv[key])

    def decr(self, key: str) -> int:
        with self._lock:
            self._kv[key] = int(self._kv.get(key) or 0) - 1
            return int(self._kv[key])

    def zadd(self, key: str, mapping: dict[str, float]) -> int:
        with self._lock:
            self._z.setdefault(key, {}).update(mapping)
            return len(mapping)

    def zscore(self, key: str, member: str) -> float | None:
        with self._lock:
            return self._z.get(key, {}).get(member)

    def zrange(self, key: str, start: int, end: int) -> list[str]:
        with self._lock:
            items = sorted(self._z.get(key, {}).items(), key=lambda par: (par[1], par[0]))
            miembros = [miembro for miembro, _ in items]
            if end < 0:
                return miembros[start:]
            return miembros[start : end + 1]

    def zrem(self, key: str, member: str) -> int:
        with self._lock:
            zona = self._z.get(key, {})
            if member not in zona:
                return 0
            del zona[member]
            return 1

    def zcard(self, key: str) -> int:
        with self._lock:
            return len(self._z.get(key, {}))

    def sadd(self, key: str, member: str) -> int:
        with self._lock:
            grupo = self._sets.setdefault(key, set())
            antes = len(grupo)
            grupo.add(member)
            return len(grupo) - antes

    def srem(self, key: str, member: str) -> int:
        with self._lock:
            grupo = self._sets.get(key, set())
            if member not in grupo:
                return 0
            grupo.remove(member)
            return 1

    def sismember(self, key: str, member: str) -> bool:
        with self._lock:
            return member in self._sets.get(key, set())


def _colas(tope: int) -> list[Semaforo]:
    return [
        semaforo_en_memoria(tope),
        semaforo_en_redis(_RedisFalso(), tope, prefijo=f"bc:llm:test:{uuid.uuid4().hex}"),
    ]


@pytest.mark.parametrize("semaforo", _colas(2), ids=["memoria", "redis"])
def test_n_hilos_no_pasan_del_tope(semaforo: Semaforo) -> None:
    tope = semaforo.tope
    lock = threading.Lock()
    estado = {"actual": 0, "maximo": 0}

    def trabajo() -> None:
        with slot("copiloto", timeout=5, semaforo=semaforo):
            with lock:
                estado["actual"] += 1
                estado["maximo"] = max(estado["maximo"], estado["actual"])
            time.sleep(0.05)
            with lock:
                estado["actual"] -= 1

    hilos = [threading.Thread(target=trabajo) for _ in range(8)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join()
    assert estado["maximo"] <= tope
    assert estado["maximo"] >= 1
    assert semaforo.max_activos <= tope
    assert semaforo.activos == 0
    assert semaforo.en_espera == 0


@pytest.mark.parametrize("semaforo", _colas(1), ids=["memoria", "redis"])
def test_el_slot_se_libera_si_la_llamada_falla(semaforo: Semaforo) -> None:
    with pytest.raises(RuntimeError, match="falla"), slot("ticket", timeout=2, semaforo=semaforo):
        assert semaforo.activos == 1
        raise RuntimeError("falla")
    assert semaforo.activos == 0
    assert semaforo.en_espera == 0


@pytest.mark.parametrize("semaforo", _colas(1), ids=["memoria", "redis"])
def test_el_timeout_no_deja_el_slot_ni_la_cola(semaforo: Semaforo) -> None:
    ocupado = threading.Event()
    sigue = threading.Event()

    def ocupar() -> None:
        with slot("ticket", timeout=3, semaforo=semaforo):
            ocupado.set()
            assert sigue.wait(3)

    hilo = threading.Thread(target=ocupar)
    hilo.start()
    assert ocupado.wait(2)
    with pytest.raises(SemaforoTimeout), slot("copiloto", timeout=0.15, semaforo=semaforo):
        pass
    assert semaforo.activos == 1
    assert semaforo.en_espera == 0
    sigue.set()
    hilo.join(3)
    assert semaforo.activos == 0


@pytest.mark.parametrize("semaforo", _colas(1), ids=["memoria", "redis"])
def test_critico_pasa_antes_que_copiloto(semaforo: Semaforo) -> None:
    ocupado = threading.Event()
    sigue = threading.Event()
    orden: list[str] = []
    lock = threading.Lock()

    def ocupar() -> None:
        with slot("segundo_plano", timeout=3, semaforo=semaforo):
            ocupado.set()
            assert sigue.wait(3)

    def esperar(prioridad: str, nombre: str) -> None:
        with slot(prioridad, timeout=3, semaforo=semaforo), lock:
            orden.append(nombre)

    titular = threading.Thread(target=ocupar)
    titular.start()
    assert ocupado.wait(2)
    copiloto = threading.Thread(target=esperar, args=("copiloto", "copiloto"))
    copiloto.start()
    _esperar_cola(semaforo, 1)
    critico = threading.Thread(target=esperar, args=("critico", "critico"))
    critico.start()
    _esperar_cola(semaforo, 2)
    sigue.set()
    titular.join(3)
    critico.join(3)
    copiloto.join(3)
    assert orden == ["critico", "copiloto"]
    assert semaforo.activos == 0


def _esperar_cola(semaforo: Semaforo, minimo: int) -> None:
    limite = time.monotonic() + 2
    while semaforo.en_espera < minimo and time.monotonic() < limite:
        time.sleep(0.01)
    assert semaforo.en_espera >= minimo


@pytest.mark.integracion
def test_redis_del_entorno_suelta_el_slot() -> None:
    import redis

    url = os.environ.get("REDIS_URL", "").strip()
    if not url:
        from basecards.plataforma.config import obtener_settings

        url = obtener_settings().redis_url
    try:
        cliente = redis.Redis.from_url(
            url,
            socket_connect_timeout=0.3,
            socket_timeout=1.0,
            decode_responses=True,
        )
        cliente.ping()
    except Exception as exc:  # noqa: BLE001 - sin Redis el caso se salta
        pytest.skip(f"Redis no responde ({type(exc).__name__})")
    semaforo = semaforo_en_redis(cliente, 1, prefijo=f"bc:llm:test:{uuid.uuid4().hex}")
    with slot("copiloto", timeout=2, semaforo=semaforo):
        assert semaforo.activos == 1
    assert semaforo.activos == 0
