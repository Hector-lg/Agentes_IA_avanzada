"""Bitácora de decisiones de E6 (aprobaciones de skill y de publicación).

Es un archivo JSONL solo de adición con cadena de hashes: cada evento guarda el hash del
anterior, así una edición o un borrado a mano se detecta con ``verificar``. El grafo la usa a
través del protocolo ``RegistroDecision``; cuando exista la auditoría de la plataforma común
(``seguridad/auditoria.py``, Integrante 4) basta con inyectar su adaptador.

Registrar es idempotente por ``id``: si el grafo se reanuda y el nodo corre otra vez, el
evento no se duplica.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

CAMPOS_OBLIGATORIOS = ("id", "tipo", "decision", "actor", "agente", "actuando_por")
HASH_INICIAL = "sha256:" + "0" * 64


class RegistroDecision(Protocol):
    def registrar(self, evento: Mapping[str, Any]) -> dict[str, Any]: ...


class BitacoraError(Exception):
    pass


def _hash(evento: Mapping[str, Any]) -> str:
    cuerpo = json.dumps(
        {k: v for k, v in evento.items() if k != "hash"},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(cuerpo.encode("utf-8")).hexdigest()


class BitacoraJSONL:
    """``RegistroDecision`` local: un evento por línea, encadenado por hash."""

    def __init__(self, ruta: Path | str) -> None:
        self.ruta = Path(ruta)
        self._candado = threading.Lock()

    def eventos(self) -> list[dict[str, Any]]:
        if not self.ruta.is_file():
            return []
        return [
            json.loads(linea)
            for linea in self.ruta.read_text(encoding="utf-8").splitlines()
            if linea.strip()
        ]

    def registrar(self, evento: Mapping[str, Any]) -> dict[str, Any]:
        faltan = [c for c in CAMPOS_OBLIGATORIOS if not evento.get(c)]
        if faltan:
            raise BitacoraError(f"al evento le faltan {', '.join(faltan)}")
        with self._candado:
            previos = self.eventos()
            for previo in previos:
                if previo.get("id") == evento["id"]:
                    return previo
            registro = {
                **dict(evento),
                "registrado": datetime.now(UTC).isoformat(timespec="seconds"),
                "anterior": previos[-1]["hash"] if previos else HASH_INICIAL,
            }
            registro["hash"] = _hash(registro)
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            with self.ruta.open("a", encoding="utf-8") as archivo:
                archivo.write(json.dumps(registro, ensure_ascii=False) + "\n")
            return registro

    def verificar(self) -> bool:
        """True si ningún evento se editó, borró o reordenó."""
        anterior = HASH_INICIAL
        for evento in self.eventos():
            if evento.get("anterior") != anterior or evento.get("hash") != _hash(evento):
                return False
            anterior = evento["hash"]
        return True


__all__ = ["BitacoraError", "BitacoraJSONL", "RegistroDecision"]
