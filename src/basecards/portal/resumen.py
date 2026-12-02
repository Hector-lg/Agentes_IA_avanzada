"""Resumen del corte para el inicio del portal: dictamen, indicadores, pipeline, pendientes y
actividad (el diseño del equipo).

Junta lo que `basecards.portal.estado` lee de cada etapa, sin correr la ingesta ni el scoring.
K-01 se calcula una sola vez por corte y sirve para E3, los indicadores y los pendientes.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq

from basecards.ingesta.corte import NOMBRE_HALLAZGOS, NOMBRE_MANIFIESTO, ruta_corte
from basecards.modelo import bundle
from basecards.modelo.consultas import dir_predicciones_corte
from basecards.modelo.puntuar import NOMBRE_EVENTO
from basecards.portal import estado
from basecards.soporte.config import cargar_reglas

GRAVES = ("critica", "alta")
# Orden de "Requiere tu atención": etapas por correr, críticos, aprobaciones de E7 y el resto.
ORDEN = {
    nivel: i for i, nivel in enumerate(["pendiente", "critica", "aprobar", *estado.SEVERIDADES[1:]])
}
COMPLETO, REVISAR, PENDIENTE, ESPERANDO = "completo", "revisar", "pendiente", "esperando"


@dataclass(frozen=True)
class Paso:
    """Una tarjeta del pipeline del corte."""

    etapa: str
    titulo: str
    tipo: str  # quién la hace: Código, ML, LLM o Persona
    estado: str
    nota: str


@dataclass(frozen=True)
class Aviso:
    """Un pendiente de "Requiere tu atención"."""

    nivel: str  # severidad del hallazgo, o "pendiente" si falta correr una etapa
    titulo: str
    detalle: str


@dataclass(frozen=True)
class Evento:
    """Una línea de la actividad reciente: lo que dejó publicado cada etapa."""

    cuando: str  # ISO 8601 en UTC
    que: str
    huella: str = ""  # SHA-256 del archivo publicado


@dataclass(frozen=True)
class Resumen:
    corte: int
    etapas: list[estado.Etapa]  # E1, E2 y E3
    manifiesto: dict[str, Any] | None
    validacion: dict[str, Any] | None
    evento: dict[str, Any] | None
    champion: dict[str, Any] | None
    k01: list[dict[str, Any]]
    reglas_total: int
    rutas: dict[str, Path]
    tickets: list[Any] = field(default_factory=list)  # bandeja de E4 (`Ticket`)
    dictamen_e4: dict[str, Any] | None = None  # `corte_dictaminar` de la política de E4

    @property
    def dictamen(self) -> str | None:
        return (self.validacion or {}).get("dictamen")

    @property
    def hallazgos_e1(self) -> list[dict[str, Any]]:
        return list((self.validacion or {}).get("hallazgos") or [])

    @property
    def reglas_con_hallazgos(self) -> list[str]:
        """Reglas de E1 que encontraron algo, sin las informativas (N-01 normaliza)."""
        return sorted(
            {h.get("regla_id", "?") for h in self.hallazgos_e1 if h.get("severidad") != "info"}
        )

    @property
    def dictamen_final(self) -> str | None:
        """'apto' o 'no apto': el de E4 si la política ya dictaminó; si no, el de E1."""
        crudo = (self.dictamen_e4 or {}).get("dictamen") or self.dictamen
        return None if crudo is None else str(crudo).replace("_", " ")

    @property
    def tickets_abiertos(self) -> list[Any]:
        return [t for t in self.tickets if t.estado != "cerrado"]

    @property
    def graves(self) -> int:
        """Hallazgos de severidad crítica o alta de E1 y K-01: los que revisa una persona."""
        todos = [h.get("severidad") for h in self.hallazgos_e1] + [h["severidad"] for h in self.k01]
        return sum(s in GRAVES for s in todos)

    @property
    def sintetico(self) -> bool:
        archivo = ((self.manifiesto or {}).get("fuente") or {}).get("archivo", "")
        return "sintetic" in archivo.lower()


def _leer(ruta: Path) -> dict[str, Any] | None:
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else None


def reglas_e1() -> int:
    """Reglas que corre la validación E1: todas las de la política menos K-01 (es de E3)."""
    return sum(regla != "K-01" for regla in cargar_reglas()["severidades"])


def publicado_e1(
    corte: int, dir_cortes: str | Path | None = None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(manifiesto, validación E1) del corte; None si la etapa no los ha publicado."""
    carpeta = ruta_corte(corte, dir_cortes or os.environ.get("DIR_CORTES") or None)
    return _leer(carpeta / NOMBRE_MANIFIESTO), _leer(carpeta / NOMBRE_HALLAZGOS)


def alerta_e1(corte: int | None = None, dir_cortes: str | Path | None = None) -> bool:
    """¿La validación E1 del corte tiene hallazgos críticos o altos? (punto rojo del menú)."""
    corte = corte or int(os.environ.get("FECHA_CORTE") or 0)
    corte = corte or (estado.cortes_disponibles(dir_cortes) or [0])[0]
    if not corte:
        return False
    _, validacion = publicado_e1(corte, dir_cortes)
    return any(h.get("severidad") in GRAVES for h in (validacion or {}).get("hallazgos") or [])


def resumen(
    corte: int,
    *,
    dir_cortes: str | Path | None = None,
    dir_predicciones: str | Path | None = None,
    dir_modelos: str | Path | None = None,
) -> Resumen:
    dir_cortes = dir_cortes or os.environ.get("DIR_CORTES") or None
    dir_modelos = dir_modelos or os.environ.get("MPDC_DIR_MODELOS") or None
    carpeta = ruta_corte(corte, dir_cortes)
    salida = dir_predicciones_corte(corte, dir_predicciones)
    rutas = {
        "manifiesto": carpeta / NOMBRE_MANIFIESTO,
        "validacion": carpeta / NOMBRE_HALLAZGOS,
        "evento": salida / NOMBRE_EVENTO,
        "predicciones": salida / "predicciones.parquet",
        "champion": bundle.dir_modelos(dir_modelos) / "champion.json",
    }
    ruta = rutas["predicciones"]
    contrato = ruta.exists() and "indicador" in pq.read_schema(ruta).names
    k01 = estado.hallazgos_k01(ruta, corte) if contrato else []
    return Resumen(
        corte=corte,
        etapas=[
            estado.etapa_e1(corte, dir_cortes=dir_cortes),
            estado.etapa_e2(corte, dir_predicciones=dir_predicciones, dir_modelos=dir_modelos),
            estado.etapa_e3(corte, dir_predicciones=dir_predicciones, hallazgos=k01),
        ],
        manifiesto=_leer(rutas["manifiesto"]),
        validacion=_leer(rutas["validacion"]),
        evento=_leer(rutas["evento"]),
        champion=_leer(rutas["champion"]),
        k01=k01,
        reglas_total=reglas_e1(),
        rutas=rutas,
        **dict(zip(("tickets", "dictamen_e4"), leer_bandeja(corte), strict=True)),
    )


def duracion(segundos: float | None) -> str:
    """85.8 → '1 min 26 s'; 41 → '41 s'."""
    if segundos is None:
        return ""
    minutos, resto = divmod(round(float(segundos)), 60)
    return f"{minutos} min {resto} s" if minutos else f"{resto} s"


def _estado_paso(etapa: estado.Etapa) -> str:
    return {estado.OK: COMPLETO, estado.ALERTA: REVISAR}.get(etapa.estado, PENDIENTE)


def leer_bandeja(corte: int) -> tuple[list[Any], dict[str, Any] | None]:
    """Tickets del corte y dictamen de la política en la bandeja del Agente de Soporte (E4).

    Solo lee: si la bandeja todavía no existe, no la crea (en Docker `data/` es de solo lectura).
    """
    from basecards.portal import soporte_vista

    if not soporte_vista.ruta_bandeja().exists():
        return [], None
    try:
        caja = soporte_vista.bandeja()
        try:
            dictamen = caja.obtener_dictamen(corte)
            return caja.listar(corte=corte), (dictamen.to_dict() if dictamen else None)
        finally:
            caja.cerrar()
    except (OSError, sqlite3.Error):
        return [], None


def pipeline(r: Resumen, aprobaciones: int = 0) -> list[Paso]:
    """E1 → E2 → E3 → E4 → E7. E3 queda completo al correr K-01; lo grave lo revisa E7.

    `aprobaciones`: propuestas de los agentes que esperan la decisión del usuario (E7).
    """
    e1, e2, e3 = r.etapas
    m = r.manifiesto or {}
    resumen_e2 = (r.evento or {}).get("resumen") or {}
    k01 = COMPLETO if e3.cifras else _estado_paso(e3)
    revision = ESPERANDO if r.graves or aprobaciones else (COMPLETO if e3.cifras else PENDIENTE)
    por_revisar = [
        f"{aprobaciones} {'aprobación pendiente' if aprobaciones == 1 else 'aprobaciones pendientes'}"
        if aprobaciones
        else "",
        f"{r.graves} hallazgos críticos o altos por revisar" if r.graves else "",
    ]
    n_tickets = len(r.tickets)
    return [
        Paso(
            "E1",
            "Ingesta y validación",
            "Código",
            _estado_paso(e1),
            f"{duracion(m.get('duracion_s'))} · {int(m['filas']):,} filas".lstrip(" ·")
            if m
            else "El corte no se ha ingerido",
        ),
        Paso(
            "E2",
            "Modelo MPDC",
            "Código · ML",
            _estado_paso(e2),
            f"{duracion(resumen_e2.get('duracion_s'))} · {e2.cifras['Modelo']}".lstrip(" ·")
            if r.evento
            else "El corte no se ha puntuado",
        ),
        Paso(
            "E3",
            "Desviaciones y diagnóstico",
            "Código + LLM",
            k01,
            f"{len(r.k01):,} cohortes fuera del intervalo" if e3.cifras else e3.resumen,
        ),
        Paso(
            "E4",
            "Tickets y escalamiento",
            "Código",
            COMPLETO if n_tickets else PENDIENTE,
            (
                f"{n_tickets} tickets en la bandeja"
                if n_tickets
                else "Los tickets salen de los hallazgos de E1 y E3"
            ),
        ),
        Paso(
            "E7",
            "Revisión humana",
            "Persona",
            revision,
            " · ".join(filter(None, por_revisar)) or "Nada por revisar",
        ),
    ]


def _redondear(texto: str) -> str:
    """'[0.13983146360913093, 0.385]' → '[0.140, 0.385]' en los títulos de los tickets."""
    return re.sub(r"\d+\.\d{4,}", lambda m: f"{float(m.group()):.3f}", texto)


def _monto(valor: float) -> str:
    return f"${valor / 1e6:,.1f} M" if valor >= 1e6 else f"${valor:,.0f}"


def avisos(r: Resumen, limite: int = 6, extra: list[Aviso] | None = None) -> list[Aviso]:
    """Lo que espera una decisión: etapas por completar, hallazgos graves y `extra` (las
    aprobaciones de E7), del más urgente al menos."""
    lista = [
        Aviso("pendiente", f"{e.clave} · {e.resumen}", e.siguiente) for e in r.etapas if e.siguiente
    ]
    lista.extend(extra or [])
    for t in r.tickets_abiertos:  # con tickets, E4 ya convirtió los K-01 graves en tickets
        if t.prioridad in GRAVES:
            estado_ticket = "En revisión manual" if t.estado == "en_revision" else "Abierto"
            confianza = f" · diagnóstico con confianza {t.confianza:.2f}" if t.confianza else ""
            lista.append(
                Aviso(
                    t.prioridad,
                    f"{t.ticket_id} · {_redondear(t.titulo)}",
                    estado_ticket + confianza,
                )
            )
    for h in r.hallazgos_e1:
        if h.get("severidad") in GRAVES:
            detalle = f"{int(h.get('filas_afectadas', 0)):,} filas ({h.get('pct_filas', 0):.1f}%)"
            if h.get("monto_involucrado"):
                detalle += f" · {_monto(float(h['monto_involucrado']))} involucrados"
            titulo = f"{h.get('regla_id', '?')} · {h.get('descripcion', '')}"
            lista.append(Aviso(h["severidad"], titulo, detalle))
    for h in [] if r.tickets else r.k01:
        if h["severidad"] in GRAVES:
            indicador = estado.NOMBRE_INDICADOR.get(h["indicador"], h["indicador"])
            c = h["cohorte"]
            partes = [c.get("VINTAGE"), c.get("STRATEGY"), c.get("PRODUCT"), c.get("CHANNEL")]
            lista.append(
                Aviso(
                    h["severidad"],
                    f"K-01 · {indicador} fuera del intervalo en MOB {h['mob']}",
                    " · ".join(str(p) for p in partes if p)
                    + (f" · {_monto(h['monto'])} de NCL" if h["monto"] else ""),
                )
            )
    lista.sort(key=lambda a: ORDEN.get(a.nivel, len(ORDEN)))
    return lista[:limite]


def actividad(r: Resumen) -> list[Evento]:
    """Lo que publicó cada etapa del corte, del más reciente al más antiguo."""
    eventos: list[Evento] = []
    m = r.manifiesto
    if m:
        if r.validacion:  # corre con la ingesta (`--validar`), justo después de guardar
            dictamen = str(r.dictamen).replace("_", " ")
            que = f"Validación E1: dictamen {dictamen}, {len(r.hallazgos_e1)} hallazgos"
            eventos.append(Evento(m["creado"], que, bundle.sha256(r.rutas["validacion"])))
        archivo = (m.get("fuente") or {}).get("archivo", "")
        huella = (m.get("parquet") or {}).get("sha256", "")
        que = f"Ingesta guardó {archivo} ({int(m['filas']):,} filas)"
        eventos.append(Evento(m["creado"], que, huella))
    if r.champion and r.champion.get("fecha"):
        que = f"MPDC v{r.champion['version']} quedó como champion"
        eventos.append(Evento(r.champion["fecha"], que, bundle.sha256(r.rutas["champion"])))
    d = r.dictamen_e4
    if d and d.get("actualizado_en"):
        que = f"El Agente de Soporte dictaminó el corte: {r.dictamen_final} ({d.get('motivo')})"
        eventos.append(Evento(d["actualizado_en"], que))
    ev = r.evento
    if ev:
        archivo = (ev.get("archivos") or {}).get("predicciones.parquet") or {}
        filas = int(archivo.get("filas") or (ev.get("resumen") or {}).get("filas_predicciones", 0))
        que = f"MPDC v{ev['version_modelo']} publicó {filas:,} predicciones"
        eventos.append(Evento(ev["creado"], que, archivo.get("sha256", "")))
    return sorted(eventos, key=lambda e: e.cuando, reverse=True)
