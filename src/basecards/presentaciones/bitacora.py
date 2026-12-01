"""Bitácora de decisiones de E6 (aprobaciones de skill y de publicación).

Es un archivo JSONL solo de adición con cadena de hashes: cada evento guarda el hash del
anterior, así una edición o un borrado a mano se detecta con ``verificar``. El grafo la usa a
través del protocolo ``RegistroDecision`` y ``RegistroDecisionCompuesto`` replica las inserciones
nuevas a la auditoría común sin duplicarlas.

Registrar es idempotente por ``id``: si el grafo se reanuda y el nodo corre otra vez, el
evento no se duplica.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Mapping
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

    def _registrar_con_estado(self, evento: Mapping[str, Any]) -> tuple[dict[str, Any], bool]:
        """Registra y devuelve ``(fila, es_nueva)`` bajo el mismo candado."""
        faltan = [c for c in CAMPOS_OBLIGATORIOS if not evento.get(c)]
        if faltan:
            raise BitacoraError(f"al evento le faltan {', '.join(faltan)}")
        with self._candado:
            previos = self.eventos()
            for previo in previos:
                if previo.get("id") == evento["id"]:
                    return previo, False
            registro = {
                **dict(evento),
                "registrado": datetime.now(UTC).isoformat(timespec="seconds"),
                "anterior": previos[-1]["hash"] if previos else HASH_INICIAL,
            }
            registro["hash"] = _hash(registro)
            self.ruta.parent.mkdir(parents=True, exist_ok=True)
            with self.ruta.open("a", encoding="utf-8") as archivo:
                archivo.write(json.dumps(registro, ensure_ascii=False) + "\n")
            return registro, True

    def registrar(self, evento: Mapping[str, Any]) -> dict[str, Any]:
        """Conserva el contrato público y oculta si la fila era repetida."""
        registro, _nuevo = self._registrar_con_estado(evento)
        return registro

    def verificar(self) -> bool:
        """True si ningún evento se editó, borró o reordenó."""
        anterior = HASH_INICIAL
        for evento in self.eventos():
            if evento.get("anterior") != anterior or evento.get("hash") != _hash(evento):
                return False
            anterior = evento["hash"]
        return True


class RegistroDecisionCompuesto:
    """Bitácora local idempotente y réplica resumida a la auditoría común."""

    def __init__(
        self,
        bitacora: BitacoraJSONL,
        registrar_auditoria: Callable[[Mapping[str, Any]], Any] | None = None,
    ) -> None:
        self.bitacora = bitacora
        self._registrar_auditoria = registrar_auditoria or _registrar_auditoria_real

    def registrar(self, evento: Mapping[str, Any]) -> dict[str, Any]:
        registro, nuevo = self.bitacora._registrar_con_estado(evento)
        if nuevo:
            self._registrar_auditoria(self._evento_auditoria(evento))
        return registro

    @staticmethod
    def _evento_auditoria(evento: Mapping[str, Any]) -> dict[str, Any]:
        """Traduce explícitamente el evento E6 al contrato común de auditoría."""
        decision = str(evento.get("decision") or "")
        comentarios = evento.get("comentarios")
        timestamp = evento.get("timestamp")
        entrada = {
            "id": evento.get("id"),
            "tipo": evento.get("tipo"),
            "propietario": evento.get("propietario"),
            "skill": evento.get("skill"),
            "version": evento.get("version"),
            "archivo": evento.get("archivo"),
            "timestamp": timestamp,
        }
        salida = {
            "decision": decision,
            "comentarios": comentarios,
            "timestamp": timestamp,
            "discrepancias": evento.get("discrepancias", evento.get("discrepancias_deck")),
        }
        return {
            "run_id": evento.get("run_id") or evento.get("id"),
            "usuario": evento.get("actor"),
            "agente": evento.get("agente"),
            "actuando_por": evento.get("actuando_por"),
            "herramienta": evento.get("herramienta") or "presentaciones",
            "entrada": entrada,
            "salida": salida,
            "decision": {
                "permitida": decision == "aprobar",
                "codigo": str(evento.get("tipo") or "e6_decision"),
                "mensaje": str(comentarios or decision),
            },
        }


def _registrar_auditoria_real(evento: Mapping[str, Any]) -> Any:
    from basecards.plataforma.auditoria import registrar

    return registrar(evento)


# Alias descriptivo para consumidores que prefieren nombrar el límite de auditoría.
AdaptadorAuditoriaE6 = RegistroDecisionCompuesto


__all__ = [
    "AdaptadorAuditoriaE6",
    "BitacoraError",
    "BitacoraJSONL",
    "RegistroDecision",
    "RegistroDecisionCompuesto",
]
