"""Registro local de cada llamada al LLM en un archivo JSONL (RNF-08, monitoreo del MVP).

``ChatConSemaforo`` deja el evento ``llm_llamada`` en el log de consola; aquí se agrega una copia
del mismo evento a un archivo, una línea JSON por llamada, para que la página de monitoreo del
portal pueda leerlo. Es lo más ligero posible: sin base de datos ni servicio extra. La telemetría
completa (CloudWatch u OpenTelemetry) es trabajo futuro.

- ``METRICAS_LLM``: ruta del archivo. ``no`` lo apaga. Por defecto,
  ``artefactos/metricas/llm_llamadas.jsonl`` (``artefactos/`` no se versiona).
- Escribir nunca rompe la llamada al LLM: si el archivo no se puede abrir, se deja un aviso en el
  log y la respuesta sigue su camino.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import structlog

log = structlog.get_logger(__name__)

RUTA_DEFAULT = Path("artefactos/metricas/llm_llamadas.jsonl")
_APAGADO = {"no", "0", "false", "off"}
_candado = threading.Lock()


def ruta_metricas() -> Path | None:
    """Archivo donde se guardan las llamadas; ``None`` si ``METRICAS_LLM=no``."""
    valor = os.environ.get("METRICAS_LLM", "").strip()
    if valor.lower() in _APAGADO:
        return None
    return Path(valor) if valor else RUTA_DEFAULT


def registrar(
    *,
    modelo: str,
    prioridad: str,
    agente: str | None,
    tokens_entrada: int | None,
    tokens_salida: int | None,
    duracion_s: float,
    error: str | None,
    fecha: datetime | None = None,
    ruta: Path | None = None,
) -> None:
    """Agrega una línea con la llamada. No lanza excepciones."""
    destino = ruta or ruta_metricas()
    if destino is None:
        return
    registro = {
        "fecha": (fecha or datetime.now(UTC)).isoformat(timespec="seconds"),
        "modelo": modelo,
        "prioridad": prioridad,
        "agente": agente,
        "tokens_entrada": tokens_entrada,
        "tokens_salida": tokens_salida,
        "duracion_s": duracion_s,
        "error": error,
    }
    linea = json.dumps(registro, ensure_ascii=False) + "\n"
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
        with _candado, destino.open("a", encoding="utf-8") as archivo:
            archivo.write(linea)
    except OSError as exc:
        log.warning("metricas_llm_no_guardadas", ruta=str(destino), error=type(exc).__name__)


def _lineas(ruta: Path) -> Iterator[dict[str, Any]]:
    with ruta.open(encoding="utf-8") as archivo:
        for linea in archivo:
            linea = linea.strip()
            if not linea:
                continue
            try:
                dato = json.loads(linea)
            except json.JSONDecodeError:
                continue  # una línea cortada (p. ej. el proceso murió al escribir) no tumba la lectura
            if isinstance(dato, dict) and dato.get("fecha"):
                yield dato


def leer(ruta: Path | None = None, desde: datetime | None = None) -> list[dict[str, Any]]:
    """Llamadas guardadas, de la más antigua a la más reciente; ``desde`` filtra por fecha (UTC)."""
    origen = ruta or ruta_metricas()
    if origen is None or not origen.exists():
        return []
    filas = []
    for dato in _lineas(origen):
        try:
            fecha = datetime.fromisoformat(str(dato["fecha"]))
        except ValueError:
            continue
        if fecha.tzinfo is None:
            fecha = fecha.replace(tzinfo=UTC)
        if desde is not None and fecha < desde:
            continue
        filas.append(dato)
    return filas


__all__ = ["RUTA_DEFAULT", "leer", "registrar", "ruta_metricas"]
