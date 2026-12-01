"""Estado del corte y de los servicios para el inicio del portal.

Lee lo que cada etapa ya dejó publicado, sin correr la ingesta ni el scoring:
- E1 (ingesta y validación): `manifest.json` y `hallazgos_e1.json` de `data/cortes/{corte}/`;
- E2 (MPDC): el evento `predicciones_listas` de `data/predicciones/{corte}/` y el champion;
- E3 (Agente de Soporte): K-01 del Integrante 2 (`comparar_curva_esperada`) sobre
  `predicciones.parquet`. Con el corte real tarda ~1.5 s.

Usa las variables de la API y los tableros: FECHA_CORTE, DIR_CORTES, DIR_PREDICCIONES y
MPDC_DIR_MODELOS. La API se consulta en PORTAL_API_URL (por defecto http://localhost:8000).
"""

from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import pyarrow.parquet as pq

from basecards.ingesta.corte import NOMBRE_HALLAZGOS, NOMBRE_MANIFIESTO, ruta_corte
from basecards.modelo.bundle import version_champion
from basecards.modelo.consultas import dir_predicciones_corte
from basecards.modelo.puntuar import NOMBRE_EVENTO
from basecards.soporte.pipeline_e3 import comparar_curva_esperada

OK, ALERTA, FALTA = "ok", "alerta", "falta"
API_DEFAULT = "http://localhost:8000"
SEVERIDADES = ["critica", "alta", "media", "baja", "info"]
NOMBRE_SEVERIDAD = {"critica": "crítica"}
NOMBRE_INDICADOR = {"tasa_ncl": "NCL", "tasa_over30": "Over30"}
NOMBRE_SERVICIO = {"postgres": "Postgres", "redis": "Redis", "ollama": "Ollama", "mlflow": "MLflow"}


@dataclass(frozen=True)
class Etapa:
    """Una etapa del flujo del corte, lista para mostrarse."""

    clave: str
    titulo: str
    estado: str
    resumen: str
    cifras: dict[str, str] = field(default_factory=dict)
    siguiente: str = ""  # comando que completa la etapa cuando falta


def _dir_cortes(dir_cortes: str | Path | None) -> str | Path | None:
    return dir_cortes or os.environ.get("DIR_CORTES") or None


def _leer_json(ruta: Path) -> dict[str, Any] | None:
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else None


def _fecha(iso: str | None) -> str:
    """'2026-11-26T23:37:41+00:00' → '2026-11-26 23:37 UTC' (las etapas guardan UTC)."""
    return f"{iso[:16].replace('T', ' ')} UTC" if iso else ""


def _ingesta(corte: int) -> str:
    return f"python -m basecards.ingesta --csv <CSV del corte> --corte {corte} --validar"


def _puntuar(corte: int) -> str:
    return f"python -m basecards.modelo.puntuar --corte {corte}"


def por_severidad(severidades: list[str]) -> str:
    """'1 crítica · 2 alta · 21 media', en orden de gravedad."""
    cuenta = Counter(severidades)
    orden = SEVERIDADES + sorted(set(cuenta) - set(SEVERIDADES))
    partes = [f"{cuenta[s]} {NOMBRE_SEVERIDAD.get(s, s)}" for s in orden if cuenta[s]]
    return " · ".join(partes) or "ninguno"


def cortes_disponibles(dir_cortes: str | Path | None = None) -> list[int]:
    """Cortes con ingesta (tienen manifiesto), del más reciente al más antiguo."""
    base = ruta_corte(0, _dir_cortes(dir_cortes)).parent  # la raíz, resuelta como en la ingesta
    if not base.is_dir():
        return []
    cortes = [
        int(d.name) for d in base.iterdir() if d.name.isdigit() and (d / NOMBRE_MANIFIESTO).exists()
    ]
    return sorted(cortes, reverse=True)


def etapa_e1(corte: int, *, dir_cortes: str | Path | None = None) -> Etapa:
    """Ingesta y validación determinista: filas del corte, dictamen y hallazgos."""
    titulo = "E1 · Ingesta y validación"
    carpeta = ruta_corte(corte, _dir_cortes(dir_cortes))
    manifiesto = _leer_json(carpeta / NOMBRE_MANIFIESTO)
    if manifiesto is None:
        return Etapa(
            "E1",
            titulo,
            FALTA,
            f"El corte {corte} no se ha ingerido.",
            siguiente=_ingesta(corte),
        )
    validacion = _leer_json(carpeta / NOMBRE_HALLAZGOS)
    cifras = {
        "Filas": f"{int(manifiesto.get('filas', 0)):,}",
        "Archivo": str((manifiesto.get("fuente") or {}).get("archivo", "")),
        "Ingerido": _fecha(manifiesto.get("creado")),
    }
    if validacion is None:
        return Etapa(
            "E1",
            titulo,
            ALERTA,
            "El corte se ingirió sin la validación E1.",
            cifras,
            siguiente=_ingesta(corte),
        )
    dictamen = str(validacion.get("dictamen", "sin dictamen"))
    hallazgos = validacion.get("hallazgos") or []
    cifras["Hallazgos"] = por_severidad([h.get("severidad", "") for h in hallazgos])
    estado = OK if dictamen == "apto" else ALERTA
    return Etapa("E1", titulo, estado, f"Dictamen: {dictamen.replace('_', ' ')}.", cifras)


def etapa_e2(
    corte: int,
    *,
    dir_predicciones: str | Path | None = None,
    dir_modelos: str | Path | None = None,
) -> Etapa:
    """Scoring del MPDC: modelo que puntuó, filas y cobertura del intervalo en las filas nuevas."""
    titulo = "E2 · Curva esperada (MPDC)"
    evento = _leer_json(dir_predicciones_corte(corte, dir_predicciones) / NOMBRE_EVENTO)
    if evento is None:
        return Etapa(
            "E2",
            titulo,
            FALTA,
            f"El corte {corte} no se ha puntuado.",
            siguiente=_puntuar(corte),
        )
    version = int(evento["version_modelo"])
    champion = version_champion(dir_modelos or os.environ.get("MPDC_DIR_MODELOS") or None)
    resumen = evento.get("resumen") or {}
    cifras = {
        "Predicciones": f"{int(resumen.get('filas_predicciones', 0)):,}",
        "Modelo": f"MPDC v{version}" + (" (champion)" if version == champion else ""),
    }
    for indicador, datos in (resumen.get("por_indicador") or {}).items():
        pct = datos.get("pct_fuera_de_intervalo_filas_nuevas")
        if pct is not None:
            nombre = NOMBRE_INDICADOR.get(indicador, indicador)
            cifras[f"Fuera de banda {nombre}"] = f"{float(pct):.1f}%"
    cifras["Puntuado"] = _fecha(evento.get("creado"))
    if champion is not None and version != champion:
        return Etapa(
            "E2",
            titulo,
            ALERTA,
            f"Se puntuó con v{version}, pero el champion ahora es v{champion}.",
            cifras,
            siguiente=_puntuar(corte),
        )
    return Etapa("E2", titulo, OK, "Predicciones publicadas para el Agente de Soporte.", cifras)


def hallazgos_k01(ruta_predicciones: str | Path, corte: int) -> list[dict[str, Any]]:
    """K-01 del Agente de Soporte sobre las predicciones publicadas, uno por cohorte."""
    pred = pd.read_parquet(ruta_predicciones)
    resultado = []
    for h in comparar_curva_esperada(predicciones=pred, corte=corte):
        detalle = h.detalle or {}
        muestra = (h.muestra or [{}])[0]
        resultado.append(
            {
                "severidad": h.severidad,
                "monto": h.monto_involucrado,
                "indicador": detalle.get("indicador") or muestra.get("indicador", ""),
                "mob": muestra.get("MOB"),
                "cohorte": detalle.get("cohorte") or {},
            }
        )
    return resultado


def etapa_e3(
    corte: int,
    *,
    dir_predicciones: str | Path | None = None,
    hallazgos: list[dict[str, Any]] | None = None,
) -> Etapa:
    """Desviaciones contra la curva esperada (K-01) que el Agente de Soporte convierte en tickets.

    `hallazgos` evita volver a correr K-01 cuando ya se calculó para el mismo corte.
    """
    titulo = "E3 · Agente de Soporte (K-01)"
    ruta = dir_predicciones_corte(corte, dir_predicciones) / "predicciones.parquet"
    if not ruta.exists():
        return Etapa(
            "E3",
            titulo,
            FALTA,
            "K-01 necesita las predicciones de E2.",
            siguiente=_puntuar(corte),
        )
    if "indicador" not in pq.read_schema(ruta).names:
        return Etapa(
            "E3",
            titulo,
            ALERTA,
            "Las predicciones tienen el formato anterior al contrato E2 → E3.",
            siguiente=_puntuar(corte),
        )
    if hallazgos is None:
        hallazgos = hallazgos_k01(ruta, corte)
    severidades = [h["severidad"] for h in hallazgos]
    cifras = {
        "Hallazgos K-01": f"{len(hallazgos):,}",
        "Por severidad": por_severidad(severidades),
        "Monto NCL en exceso": f"${sum(h['monto'] for h in hallazgos):,.0f}",
    }
    graves = sum(s in ("critica", "alta") for s in severidades)
    if graves:
        resumen = f"{graves} hallazgos de severidad crítica o alta piden revisión prioritaria."
        return Etapa("E3", titulo, ALERTA, resumen, cifras)
    return Etapa("E3", titulo, OK, "Sin desviaciones graves contra la curva esperada.", cifras)


def estado_corte(
    corte: int,
    *,
    dir_cortes: str | Path | None = None,
    dir_predicciones: str | Path | None = None,
    dir_modelos: str | Path | None = None,
) -> list[Etapa]:
    """E1 → E2 → E3 del corte."""
    return [
        etapa_e1(corte, dir_cortes=dir_cortes),
        etapa_e2(corte, dir_predicciones=dir_predicciones, dir_modelos=dir_modelos),
        etapa_e3(corte, dir_predicciones=dir_predicciones),
    ]


def url_api(url: str | None = None) -> str:
    return (url or os.environ.get("PORTAL_API_URL") or API_DEFAULT).rstrip("/")


def salud_servicios(
    url: str | None = None, *, cliente: httpx.Client | None = None, timeout: float = 10.0
) -> dict[str, Any]:
    """`/health` de la plataforma y `/salud` del MPDC. Si la API no responde, lo informa.

    Ninguna de las dos rutas pide JWT. `plataforma` y `mpdc` quedan en None sin respuesta.
    `/health` espera hasta 2 s por cada dependencia caída, de ahí el `timeout` holgado.
    """
    base = url_api(url)
    propio = cliente is None
    cliente = cliente or httpx.Client(timeout=timeout)
    resultado: dict[str, Any] = {"api": base, "plataforma": None, "mpdc": None}
    try:
        for clave, ruta in (("plataforma", "/health"), ("mpdc", "/salud")):
            try:
                resultado[clave] = cliente.get(base + ruta).json()
            except (httpx.HTTPError, ValueError):
                resultado[clave] = None
    finally:
        if propio:
            cliente.close()
    return resultado


def resumen_servicios(salud: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(servicio, texto, nivel) por componente; nivel: ok | omitido | error."""
    filas = [
        (
            NOMBRE_SERVICIO.get(nombre, nombre),
            str(valor),
            valor if valor in ("ok", "omitido") else "error",
        )
        for nombre, valor in (salud.get("plataforma") or {}).items()
        if nombre != "status"
    ]
    mpdc = salud.get("mpdc")
    if salud.get("plataforma") is None and mpdc is not None:
        filas.append(("Plataforma", "sin respuesta", "error"))
    if mpdc is not None:
        if mpdc.get("estado") == "ok":
            modelo = mpdc.get("modelo") or {}
            filas.append(("MPDC", f"v{modelo.get('version')} · corte {mpdc.get('corte')}", "ok"))
        else:
            filas.append(("MPDC", str(mpdc.get("estado", "error")), "error"))
    return filas
