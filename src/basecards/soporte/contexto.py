"""Precarga de contexto para diagnosticar (Manual §3 / RA-06, RA-08 stub)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from basecards.soporte.config import ROOT, cargar_plantillas_diagnostico, cargar_reglas
from basecards.soporte.hallazgos import Hallazgo

SEED_INCIDENTES = ROOT / "data" / "incidentes" / "seed.json"
DOCS_DIR = ROOT / "docs"


@dataclass
class ContextoPrecargado:
    hallazgo_id: str
    regla: dict[str, Any]
    docs: list[dict[str, str]] = field(default_factory=list)
    incidentes_similares: list[dict[str, Any]] = field(default_factory=list)
    similitud_max: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _cargar_seed_incidentes() -> list[dict[str, Any]]:
    if not SEED_INCIDENTES.exists():
        return []
    with SEED_INCIDENTES.open(encoding="utf-8") as f:
        data = json.load(f)
    return list(data) if isinstance(data, list) else []


def _texto_regla(regla_id: str) -> dict[str, Any]:
    reglas = cargar_reglas()
    plantillas = cargar_plantillas_diagnostico()
    sev = (reglas.get("severidades") or {}).get(regla_id, "media")
    plantilla = (
        (plantillas.get("plantillas") or {}).get(regla_id) or plantillas.get("default") or {}
    )
    return {
        "regla_id": regla_id,
        "severidad_default": sev,
        "descripcion_plantilla": plantilla.get("causa_probable"),
        "categoria_sugerida": plantilla.get("categoria_causa"),
        "solucion_sugerida": plantilla.get("solucion_sugerida"),
    }


def _fragmentos_docs(consulta: str, *, k: int = 5) -> list[dict[str, str]]:
    """Búsqueda trivial por keywords en docs/ (stub sin embeddings)."""
    tokens = {t.lower() for t in re.findall(r"[a-zA-ZáéíóúñÁÉÍÓÚÑ0-9_-]{3,}", consulta)}
    if not tokens or not DOCS_DIR.exists():
        return []

    hits: list[tuple[int, Path, str]] = []
    for ruta in DOCS_DIR.glob("*.md"):
        try:
            texto = ruta.read_text(encoding="utf-8")
        except OSError:
            continue
        lower = texto.lower()
        score = sum(1 for t in tokens if t in lower)
        if score <= 0:
            continue
        # Primer párrafo útil
        fragmento = " ".join(texto.split())[:400]
        hits.append((score, ruta, fragmento))

    hits.sort(key=lambda x: x[0], reverse=True)
    return [
        {"fuente": str(path.relative_to(ROOT)), "score": str(score), "fragmento": frag}
        for score, path, frag in hits[:k]
    ]


def _similitud_incidente(hallazgo: Hallazgo, incidente: dict[str, Any]) -> float:
    score = 0.0
    if incidente.get("regla_id") == hallazgo.regla_id:
        score += 0.7
    desc = (hallazgo.descripcion or "").lower()
    texto_inc = " ".join(
        str(incidente.get(k, "")) for k in ("descripcion", "causa", "solucion")
    ).lower()
    tokens_h = set(re.findall(r"[a-z0-9_]{3,}", desc))
    tokens_i = set(re.findall(r"[a-z0-9_]{3,}", texto_inc))
    if tokens_h and tokens_i:
        overlap = len(tokens_h & tokens_i) / max(len(tokens_h), 1)
        score += 0.3 * min(1.0, overlap)
    # Dimensiones en detalle/cohorte
    dims = set(incidente.get("dimensiones") or [])
    detalle_txt = json.dumps(hallazgo.detalle, default=str)
    if any(d in detalle_txt for d in dims):
        score += 0.1
    return round(min(1.0, score), 4)


def incidentes_buscar_similares(hallazgo: Hallazgo, *, k: int = 5) -> list[dict[str, Any]]:
    seed = _cargar_seed_incidentes()
    ranked = []
    for inc in seed:
        sim = _similitud_incidente(hallazgo, inc)
        if sim <= 0:
            continue
        ranked.append({**inc, "similitud": sim})
    ranked.sort(key=lambda x: x["similitud"], reverse=True)
    return ranked[:k]


def precargar_contexto(
    hallazgo: Hallazgo, *, k_docs: int = 5, k_incidentes: int = 5
) -> ContextoPrecargado:
    """Nodo determinista: regla + docs + hasta 5 incidentes similares (stub)."""
    hallazgo_id = str(hallazgo.detalle.get("hallazgo_id") or hallazgo.regla_id)
    regla = _texto_regla(hallazgo.regla_id)
    consulta = f"{hallazgo.regla_id} {hallazgo.descripcion}"
    docs = _fragmentos_docs(consulta, k=k_docs)
    incidentes = incidentes_buscar_similares(hallazgo, k=k_incidentes)
    sim_max = max((float(i.get("similitud", 0.0)) for i in incidentes), default=0.0)
    return ContextoPrecargado(
        hallazgo_id=hallazgo_id,
        regla=regla,
        docs=docs,
        incidentes_similares=incidentes,
        similitud_max=sim_max,
    )
