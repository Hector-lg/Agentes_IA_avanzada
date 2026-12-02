"""Índice de conversaciones del Copiloto.

El checkpointer guarda el estado del grafo, no una lista por usuario. Este
índice vive en el ``PostgresStore`` (namespace ``usuarios / user_id / sesiones``)
y, si no hay store, en memoria del proceso.
"""

from __future__ import annotations

import threading
from typing import Any, Protocol

from basecards.plataforma.memoria import namespace_sesiones


class IndiceSesiones(Protocol):
    """Guarda y lista las conversaciones de un usuario."""

    def guardar(self, user_id: str, thread_id: str, registro: dict[str, Any]) -> None: ...

    def actualizar(self, user_id: str, thread_id: str, cambios: dict[str, Any]) -> None: ...

    def obtener(self, user_id: str, thread_id: str) -> dict[str, Any] | None: ...

    def listar(self, user_id: str, limite: int) -> list[dict[str, Any]]: ...


class IndiceMemoria:
    """Índice del proceso. Las pruebas y el arranque sin store usan este."""

    def __init__(self) -> None:
        self._candado = threading.Lock()
        self._filas: dict[tuple[str, str], dict[str, Any]] = {}

    def guardar(self, user_id: str, thread_id: str, registro: dict[str, Any]) -> None:
        with self._candado:
            self._filas[(user_id, thread_id)] = dict(registro)

    def actualizar(self, user_id: str, thread_id: str, cambios: dict[str, Any]) -> None:
        with self._candado:
            actual = self._filas.get((user_id, thread_id))
            if actual is None:
                return
            actual.update(cambios)

    def obtener(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._candado:
            fila = self._filas.get((user_id, thread_id))
            return None if fila is None else dict(fila)

    def listar(self, user_id: str, limite: int) -> list[dict[str, Any]]:
        with self._candado:
            propias = [
            dict(fila)
            for (dueño, _hilo), fila in self._filas.items()
            if dueño == user_id
        ]
        propias.sort(key=lambda fila: str(fila.get("actualizado") or ""), reverse=True)
        return propias[:limite]


class IndiceStore:
    """El mismo índice en ``PostgresStore``. La clave es el ``thread_id``."""

    def __init__(self, store: Any) -> None:
        self._store = store

    def guardar(self, user_id: str, thread_id: str, registro: dict[str, Any]) -> None:
        self._store.put(namespace_sesiones(user_id), thread_id, dict(registro))

    def actualizar(self, user_id: str, thread_id: str, cambios: dict[str, Any]) -> None:
        actual = self.obtener(user_id, thread_id)
        if actual is None:
            return
        actual.update(cambios)
        self.guardar(user_id, thread_id, actual)

    def obtener(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        item = self._store.get(namespace_sesiones(user_id), thread_id)
        if item is None:
            return None
        valor = getattr(item, "value", None)
        if not isinstance(valor, dict):
            return None
        return dict(valor)

    def listar(self, user_id: str, limite: int) -> list[dict[str, Any]]:
        tope = min(max(limite, 1), 200)
        items = self._store.search(namespace_sesiones(user_id), limit=200)
        filas = []
        for item in items:
            valor = getattr(item, "value", None)
            if isinstance(valor, dict):
                filas.append(dict(valor))
        filas.sort(key=lambda fila: str(fila.get("actualizado") or ""), reverse=True)
        return filas[:tope]
