"""Bandeja local de tickets (MVP SQLite) — RA-09…RA-12."""

from __future__ import annotations

import json
import sqlite3
import uuid
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from basecards.soporte.config import ROOT
from basecards.soporte.hallazgos import Hallazgo

DEFAULT_DB = ROOT / "data" / "tickets" / "bandeja.sqlite3"


def _ahora() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class Ticket:
    ticket_id: str
    hallazgo_id: str
    corte: int
    regla_id: str
    prioridad: str
    confianza: float
    estado: str  # abierto | en_revision | cerrado
    titulo: str
    descripcion: str
    categoria_causa: str | None = None
    causa_probable: str | None = None
    solucion_sugerida: str | None = None
    evidencia: list[dict[str, Any]] = field(default_factory=list)
    etiquetas: list[str] = field(default_factory=list)
    comentarios: list[dict[str, str]] = field(default_factory=list)
    feedback: str | None = None  # util | no_util | None
    campos: dict[str, Any] = field(default_factory=dict)
    creado_en: str = field(default_factory=_ahora)
    actualizado_en: str = field(default_factory=_ahora)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DictamenCorte:
    corte: int
    dictamen: str  # apto | no_apto
    motivo: str
    tickets_abiertos: int
    actualizado_en: str = field(default_factory=_ahora)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class BandejaTickets:
    """Bandeja local con undo de la última escritura (RA-12 mínimo)."""

    def __init__(self, ruta: str | Path | None = None, *, memoria: bool = False) -> None:
        if memoria:
            self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            path = Path(ruta) if ruta else DEFAULT_DB
            path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._undo: list[dict[str, Any]] = []
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS tickets (
                ticket_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS dictamenes (
                corte INTEGER PRIMARY KEY,
                payload TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def cerrar(self) -> None:
        self._conn.close()

    # --- persistencia interna ---

    def _guardar_ticket(self, ticket: Ticket) -> None:
        ticket.actualizado_en = _ahora()
        self._conn.execute(
            "INSERT OR REPLACE INTO tickets(ticket_id, payload) VALUES (?, ?)",
            (ticket.ticket_id, json.dumps(ticket.to_dict(), ensure_ascii=False)),
        )
        self._conn.commit()

    def _leer_ticket(self, ticket_id: str) -> Ticket | None:
        row = self._conn.execute(
            "SELECT payload FROM tickets WHERE ticket_id = ?", (ticket_id,)
        ).fetchone()
        if not row:
            return None
        data = json.loads(row["payload"])
        return Ticket(**data)

    def _snapshot(self, tipo: str, **payload: Any) -> None:
        self._undo.append({"tipo": tipo, **deepcopy(payload)})

    # --- API pública ---

    def ticket_crear(self, hallazgo: Hallazgo, *, corte: int | None = None) -> Ticket:
        """Crea un ticket por hallazgo consolidado/enriquecido."""
        detalle = hallazgo.detalle or {}
        hallazgo_id = str(
            detalle.get("hallazgo_id") or f"{hallazgo.regla_id}-{uuid.uuid4().hex[:8]}"
        )
        corte_id = int(corte or detalle.get("corte") or 202609)
        prio = (detalle.get("prioridad") or {}).get("prioridad") or hallazgo.severidad
        conf = float((detalle.get("confianza") or {}).get("confianza") or 0.0)
        diag = detalle.get("diagnostico") or {}

        ticket = Ticket(
            ticket_id=f"TCK-{uuid.uuid4().hex[:10]}",
            hallazgo_id=hallazgo_id,
            corte=corte_id,
            regla_id=hallazgo.regla_id,
            prioridad=str(prio).lower(),
            confianza=conf,
            estado="en_revision"
            if (detalle.get("confianza") or {}).get("requiere_revision_humana")
            else "abierto",
            titulo=f"{hallazgo.regla_id}: {hallazgo.descripcion[:120]}",
            descripcion=hallazgo.descripcion,
            categoria_causa=diag.get("categoria_causa"),
            causa_probable=diag.get("causa_probable"),
            solucion_sugerida=diag.get("solucion_sugerida"),
            evidencia=list(diag.get("evidencia") or []),
            etiquetas=[hallazgo.regla_id, str(prio).lower()],
            campos={
                "filas_afectadas": hallazgo.filas_afectadas,
                "monto_involucrado": hallazgo.monto_involucrado,
                "severidad": hallazgo.severidad,
                "muestra": hallazgo.muestra[:5],
                "politica": detalle.get("politica"),
            },
        )
        self._snapshot("ticket_crear", ticket_id=ticket.ticket_id, previo=None)
        self._guardar_ticket(ticket)
        return ticket

    def ticket_comentar(self, ticket_id: str, texto: str, *, autor: str = "agente") -> Ticket:
        ticket = self._leer_ticket(ticket_id)
        if ticket is None:
            raise KeyError(f"ticket no encontrado: {ticket_id}")
        self._snapshot("ticket_comentar", ticket_id=ticket_id, previo=ticket.to_dict())
        ticket.comentarios.append({"autor": autor, "texto": texto, "en": _ahora()})
        self._guardar_ticket(ticket)
        return ticket

    def ticket_actualizar_campos(
        self,
        ticket_id: str,
        *,
        prioridad: str | None = None,
        etiquetas: list[str] | None = None,
        estado: str | None = None,
        campos: dict[str, Any] | None = None,
    ) -> Ticket:
        ticket = self._leer_ticket(ticket_id)
        if ticket is None:
            raise KeyError(f"ticket no encontrado: {ticket_id}")
        self._snapshot("ticket_actualizar_campos", ticket_id=ticket_id, previo=ticket.to_dict())
        if prioridad is not None:
            ticket.prioridad = prioridad.lower()
        if etiquetas is not None:
            ticket.etiquetas = list(etiquetas)
        if estado is not None:
            ticket.estado = estado
        if campos:
            ticket.campos.update(campos)
        self._guardar_ticket(ticket)
        return ticket

    def registrar_feedback(self, ticket_id: str, feedback: str) -> Ticket:
        """RA-11: util | no_util."""
        if feedback not in {"util", "no_util"}:
            raise ValueError("feedback debe ser 'util' o 'no_util'")
        ticket = self._leer_ticket(ticket_id)
        if ticket is None:
            raise KeyError(f"ticket no encontrado: {ticket_id}")
        self._snapshot("feedback", ticket_id=ticket_id, previo=ticket.to_dict())
        ticket.feedback = feedback
        self._guardar_ticket(ticket)
        return ticket

    def corte_dictaminar(
        self,
        corte: int,
        dictamen: str,
        *,
        motivo: str = "",
        forzar: bool = False,
    ) -> DictamenCorte:
        """Marca apto / no_apto. 'no_apto' requiere hallazgo crítico salvo forzar."""
        if dictamen not in {"apto", "no_apto"}:
            raise ValueError("dictamen debe ser 'apto' o 'no_apto'")

        tickets = self.listar(corte=corte)
        criticos = [t for t in tickets if t.prioridad == "critica" and t.estado != "cerrado"]
        if dictamen == "no_apto" and not criticos and not forzar:
            raise PermissionError(
                "corte_dictaminar:no_apto requiere al menos un ticket crítico abierto"
            )

        previo = self.obtener_dictamen(corte)
        self._snapshot(
            "corte_dictaminar",
            corte=corte,
            previo=previo.to_dict() if previo else None,
        )
        resultado = DictamenCorte(
            corte=corte,
            dictamen=dictamen,
            motivo=motivo or ("hallazgos críticos" if dictamen == "no_apto" else "sin críticos"),
            tickets_abiertos=len([t for t in tickets if t.estado != "cerrado"]),
        )
        self._conn.execute(
            "INSERT OR REPLACE INTO dictamenes(corte, payload) VALUES (?, ?)",
            (corte, json.dumps(resultado.to_dict(), ensure_ascii=False)),
        )
        self._conn.commit()
        return resultado

    def obtener_dictamen(self, corte: int) -> DictamenCorte | None:
        row = self._conn.execute(
            "SELECT payload FROM dictamenes WHERE corte = ?", (corte,)
        ).fetchone()
        if not row:
            return None
        return DictamenCorte(**json.loads(row["payload"]))

    def listar(self, *, corte: int | None = None) -> list[Ticket]:
        rows = self._conn.execute("SELECT payload FROM tickets").fetchall()
        tickets = [Ticket(**json.loads(r["payload"])) for r in rows]
        if corte is not None:
            tickets = [t for t in tickets if t.corte == int(corte)]
        return tickets

    def obtener(self, ticket_id: str) -> Ticket | None:
        return self._leer_ticket(ticket_id)

    def deshacer(self) -> dict[str, Any] | None:
        """Deshace la última escritura (RA-12 mínimo)."""
        if not self._undo:
            return None
        op = self._undo.pop()
        tipo = op["tipo"]

        if tipo == "ticket_crear":
            self._conn.execute("DELETE FROM tickets WHERE ticket_id = ?", (op["ticket_id"],))
            self._conn.commit()
        elif tipo in {"ticket_comentar", "ticket_actualizar_campos", "feedback"}:
            previo = op.get("previo")
            if previo:
                self._conn.execute(
                    "INSERT OR REPLACE INTO tickets(ticket_id, payload) VALUES (?, ?)",
                    (op["ticket_id"], json.dumps(previo, ensure_ascii=False)),
                )
                self._conn.commit()
        elif tipo == "corte_dictaminar":
            previo = op.get("previo")
            if previo is None:
                self._conn.execute("DELETE FROM dictamenes WHERE corte = ?", (op["corte"],))
            else:
                self._conn.execute(
                    "INSERT OR REPLACE INTO dictamenes(corte, payload) VALUES (?, ?)",
                    (op["corte"], json.dumps(previo, ensure_ascii=False)),
                )
            self._conn.commit()
        return {"deshecho": tipo, "detalle": {k: v for k, v in op.items() if k != "previo"}}


def aplicar_acciones_politica(
    bandeja: BandejaTickets,
    hallazgo: Hallazgo,
    *,
    corte: int | None = None,
) -> dict[str, Any]:
    """Ejecuta las acciones de ``detalle.politica`` sobre la bandeja local."""
    detalle = hallazgo.detalle or {}
    acciones = list((detalle.get("politica") or {}).get("acciones") or ["ticket_crear"])
    corte_id = int(corte or detalle.get("corte") or 202609)
    resultado: dict[str, Any] = {
        "acciones": [],
        "ticket_id": None,
        "dictamen": None,
        "notificaciones": [],
    }

    ticket: Ticket | None = None
    if any(a.startswith("ticket_") or a == "marcar_revision_manual" for a in acciones):
        ticket = bandeja.ticket_crear(hallazgo, corte=corte_id)
        resultado["ticket_id"] = ticket.ticket_id
        resultado["acciones"].append("ticket_crear")

    if ticket and "ticket_comentar" in acciones:
        diag = detalle.get("diagnostico") or {}
        texto = (
            f"Diagnóstico ({diag.get('categoria_causa', 'n/d')}): "
            f"{diag.get('causa_probable', hallazgo.descripcion)}"
        )
        bandeja.ticket_comentar(ticket.ticket_id, texto)
        resultado["acciones"].append("ticket_comentar")

    if ticket and "ticket_actualizar_campos" in acciones:
        bandeja.ticket_actualizar_campos(
            ticket.ticket_id,
            prioridad=(detalle.get("prioridad") or {}).get("prioridad"),
            etiquetas=[hallazgo.regla_id, "auto"],
            campos={"actualizado_por_politica": True},
        )
        resultado["acciones"].append("ticket_actualizar_campos")

    if ticket and "marcar_revision_manual" in acciones:
        bandeja.ticket_actualizar_campos(ticket.ticket_id, estado="en_revision")
        resultado["acciones"].append("marcar_revision_manual")

    for accion in acciones:
        if accion.startswith("notificar:"):
            resultado["notificaciones"].append(accion.split(":", 1)[1])
            resultado["acciones"].append(accion)

    if "corte_dictaminar:no_apto" in acciones:
        try:
            d = bandeja.corte_dictaminar(
                corte_id, "no_apto", motivo=f"política por {hallazgo.regla_id}"
            )
            resultado["dictamen"] = d.to_dict()
            resultado["acciones"].append("corte_dictaminar:no_apto")
        except PermissionError as exc:
            resultado["dictamen_error"] = str(exc)

    return resultado
