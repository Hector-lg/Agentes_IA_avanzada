"""Cómo habla la página E7 con la API: revisión humana (cola de aprobación) y bitácora.

Con login, todo va a la API con el token del usuario (RP-03): `/aprobaciones` y `/auditoria`.
La API vuelve a validar el rol con `policy.check`; aquí solo se decide qué mostrar. Cada
lectura queda en la bitácora, así que la página guarda lo que leyó y no vuelve a pedirlo en
cada clic.

En modo local (`PORTAL_SIN_LOGIN=1`) no hay token: la página usa datos de ejemplo, con una
cadena de hashes real armada con `basecards.plataforma.auditoria`, y lo marca en pantalla.
"""

from __future__ import annotations

import json
from collections.abc import MutableMapping
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import quote
from uuid import uuid4

import httpx
import pandas as pd

from basecards.plataforma.auditoria import HASH_INICIAL, preparar_fila, verificar_cadena
from basecards.plataforma.policy import ROLES_APROBACION
from basecards.portal.cliente import ClienteAPI
from basecards.portal.sesion import Usuario, sin_login

# Mismos roles que `policy` da a las lecturas de la API (`_ROLES_LECTURA_HTTP`).
ROLES_BITACORA = frozenset({"auditor", "admin"})  # auditoria_leer y auditoria_verificar
ROLES_EXPORTAR = frozenset({"auditor"})  # auditoria_exportar
ROLES_PAGINA = ROLES_APROBACION | ROLES_BITACORA  # aprobaciones_leer
NOMBRE_AGENTE = {"copiloto": "Copiloto", "soporte": "Agente de Soporte"}
NIVELES = ("bajo", "medio", "alto", "critico")
ESTADOS = {
    "pendiente": ("Por aprobar", "durazno"),
    "aprobada": ("Aprobada", "menta"),
    "rechazada": ("Rechazada", "rosa"),
}


class ErrorAuditoria(Exception):
    """La acción no se pudo hacer; `str(e)` es el motivo para mostrarlo tal cual."""


class Backend(Protocol):
    ejemplo: bool

    def aprobaciones(self, estado: str) -> list[dict[str, Any]]: ...

    def aprobacion(self, aprobacion_id: str) -> dict[str, Any]: ...

    def resolver(
        self, aprobacion_id: str, decision: str, comentarios: str | None
    ) -> dict[str, Any]: ...

    def bitacora(self, **filtros: Any) -> dict[str, Any]: ...

    def verificar(self) -> dict[str, Any]: ...

    def exportar(self) -> bytes: ...


def titulo_resumen(resumen: str | None) -> str:
    """El resumen de la API es el motivo de la revisión o, si no hay, el nivel de riesgo."""
    texto = (resumen or "").strip()
    if texto in NIVELES:
        return f"Riesgo {texto}"
    return texto or "Propuesta del agente"


def ve_bitacora(usuario: Usuario) -> bool:
    return bool(set(usuario.roles) & ROLES_BITACORA)


def puede_exportar(usuario: Usuario) -> bool:
    return bool(set(usuario.roles) & ROLES_EXPORTAR)


def puede_resolver(usuario: Usuario, fila: dict[str, Any]) -> bool:
    """Solo el rol que pide la fila decide (`policy`); auditor y admin solo leen."""
    rol = str(fila.get("rol_requerido") or "")
    return fila.get("estado") == "pendiente" and rol in ROLES_APROBACION and rol in usuario.roles


def error_de_decision(decision: str, comentarios: str | None) -> str | None:
    """Lo que la API rechazaría con 422, dicho antes de llamarla."""
    if decision not in {"aprobar", "rechazar"}:
        return "La decisión debe ser aprobar o rechazar."
    if decision == "rechazar" and not (comentarios or "").strip():
        return "Para rechazar, escribe por qué en el comentario."
    return None


class BackendAPI:
    """`/aprobaciones` y `/auditoria` de la API con el token del usuario."""

    ejemplo = False

    def __init__(self, api: ClienteAPI) -> None:
        self.api = api

    def _pedir(self, metodo: str, ruta: str, **kwargs: Any) -> httpx.Response:
        try:
            respuesta = self.api.pedir(metodo, ruta, **kwargs)
        except httpx.HTTPError as exc:
            raise ErrorAuditoria(f"La API no respondió en {self.api.base}: {exc}") from exc
        if respuesta.status_code == 404:
            raise ErrorAuditoria("La aprobación ya no existe o no le corresponde a tu rol.")
        if respuesta.status_code == 409:
            raise ErrorAuditoria("La aprobación ya estaba resuelta; actualiza la bandeja.")
        if respuesta.status_code >= 400:
            try:
                detalle = respuesta.json().get("detail")
            except (ValueError, AttributeError):
                detalle = None
            if isinstance(detalle, list):  # 422 de FastAPI: lista de errores
                detalle = "; ".join(str(d.get("msg", d)) for d in detalle if isinstance(d, dict))
            raise ErrorAuditoria(str(detalle or respuesta.reason_phrase))
        return respuesta

    def aprobaciones(self, estado: str) -> list[dict[str, Any]]:
        return self._pedir("GET", "/aprobaciones", params={"estado": estado}).json()

    def aprobacion(self, aprobacion_id: str) -> dict[str, Any]:
        return self._pedir("GET", f"/aprobaciones/{quote(aprobacion_id, safe='')}").json()

    def resolver(
        self, aprobacion_id: str, decision: str, comentarios: str | None
    ) -> dict[str, Any]:
        error = error_de_decision(decision, comentarios)
        if error:
            raise ErrorAuditoria(error)
        cuerpo = {"decision": decision, "comentarios": (comentarios or "").strip() or None}
        ruta = f"/aprobaciones/{quote(aprobacion_id, safe='')}"
        return self._pedir("POST", ruta, json=cuerpo).json()

    def bitacora(self, **filtros: Any) -> dict[str, Any]:
        params = {
            clave: (valor.isoformat() if isinstance(valor, datetime) else valor)
            for clave, valor in filtros.items()
            if valor not in (None, "")
        }
        return self._pedir("GET", "/auditoria", params=params).json()

    def verificar(self) -> dict[str, Any]:
        return self._pedir("GET", "/auditoria/verificar").json()

    def exportar(self) -> bytes:
        return self._pedir("GET", "/auditoria/exportar").content


def _ahora() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _borrador(nivel: str, accion: str, memo: str, cifra: str) -> dict[str, Any]:
    return {
        "nivel_riesgo": nivel,
        "rentabilidad_esperada": None,
        "confianza": 0.82,
        "evidencia": [{"herramienta": "mpdc_score_cohorte", "cifra": cifra, "llamada_id": "c1"}],
        "drivers": [],
        "accion_sugerida": accion,
        "borrador_memo": memo,
        "requiere_revision_humana": True,
    }


class BackendEjemplo:
    """Modo local: una cola y una bitácora de ejemplo, en memoria de la sesión."""

    ejemplo = True

    def __init__(self, usuario: str = "local") -> None:
        self.usuario = usuario
        self._filas: list[dict[str, Any]] = []
        self._cola: dict[str, dict[str, Any]] = {}
        for evento in (
            ("ana.ejemplo", "copiloto", "cubo_consultar", True, "", {"corte": 202609}),
            ("ana.ejemplo", "copiloto", "mpdc_score_cohorte", True, "", {"vintage": 202606}),
            ("ana.ejemplo", "copiloto", "cubo_escribir", False, "prohibida", {"tabla": "cubo"}),
            ("luis.ejemplo", "soporte", "ticket_crear", True, "", {"regla": "R-10"}),
        ):
            self._registrar(*evento)
        ejemplos = (
            ("alto", "escalar", "NCL de 202606 Joy Internet sobre la banda.", "NCL 4.1%", None),
            ("medio", "ajustar", "Over30 de 202511 Descubre en el límite.", "Over30 19.9%", None),
            ("bajo", "monitorear", "Recalibration 2.0 dentro de la banda.", "NCL 1.2%", "aprobada"),
        )
        motivos = ("Riesgo alto: el memo pide escalar", "", "")
        for i, (nivel, accion, memo, cifra, estado) in enumerate(ejemplos, start=1):
            fila_id = f"ejemplo-{i}"
            self._cola[fila_id] = {
                "id": fila_id,
                "agente": "copiloto",
                "rol_requerido": "analista",
                "estado": estado or "pendiente",
                "thread_id": f"ana.ejemplo:{uuid4().hex[:8]}",
                "creado_en": f"2026-12-01T1{i}:0{i}:00+00:00",
                "payload": {
                    "borrador": _borrador(nivel, accion, memo, cifra),
                    **({"motivo": motivos[i - 1]} if motivos[i - 1] else {}),
                },
                "resuelto_por": "ana.ejemplo" if estado else None,
                "resuelto_en": "2026-12-01T15:00:00+00:00" if estado else None,
                "comentarios": None,
            }

    def _registrar(
        self,
        usuario: str,
        agente: str,
        herramienta: str,
        permitida: bool,
        codigo: str,
        entrada: Any,
    ) -> None:
        anterior = self._filas[-1]["hash"] if self._filas else HASH_INICIAL
        mensaje = "" if permitida else f"No ejecuté {herramienta}: ningún agente puede escribir."
        fila = preparar_fila(
            {
                "usuario": usuario,
                "agente": agente,
                "herramienta": herramienta,
                "entrada": entrada,
                "salida": "ok" if permitida else None,
                "decision": {"permitida": permitida, "codigo": codigo, "mensaje": mensaje},
            },
            anterior,
        )
        fila["id"] = len(self._filas) + 1
        self._filas.append(fila)

    def aprobaciones(self, estado: str) -> list[dict[str, Any]]:
        filas = [f for f in self._cola.values() if not estado or f["estado"] == estado]
        filas.sort(key=lambda f: f["creado_en"], reverse=True)
        return [
            {
                "id": f["id"],
                "agente": f["agente"],
                "rol_requerido": f["rol_requerido"],
                "estado": f["estado"],
                "solicitante": f["thread_id"].split(":")[0],
                "creado_en": f["creado_en"],
                "resumen": f["payload"].get("motivo") or f["payload"]["borrador"]["nivel_riesgo"],
            }
            for f in filas
        ]

    def aprobacion(self, aprobacion_id: str) -> dict[str, Any]:
        if aprobacion_id not in self._cola:
            raise ErrorAuditoria("La aprobación ya no existe o no le corresponde a tu rol.")
        return dict(self._cola[aprobacion_id])

    def resolver(
        self, aprobacion_id: str, decision: str, comentarios: str | None
    ) -> dict[str, Any]:
        error = error_de_decision(decision, comentarios)
        if error:
            raise ErrorAuditoria(error)
        fila = self.aprobacion(aprobacion_id)
        if fila["estado"] != "pendiente":
            raise ErrorAuditoria("La aprobación ya estaba resuelta; actualiza la bandeja.")
        estado = "aprobada" if decision == "aprobar" else "rechazada"
        self._cola[aprobacion_id].update(
            estado=estado,
            resuelto_por=self.usuario,
            resuelto_en=_ahora(),
            comentarios=(comentarios or "").strip() or None,
        )
        self._registrar(self.usuario, "copiloto", "resolver_aprobacion", True, "", decision)
        return {"id": aprobacion_id, "decision": decision, "estado": estado}

    def bitacora(self, **filtros: Any) -> dict[str, Any]:
        limite = int(filtros.get("limite") or 50)
        desde_id = filtros.get("desde_id")
        filas = [
            f
            for f in reversed(self._filas)
            if (desde_id is None or f["id"] < desde_id)
            and (not filtros.get("usuario") or f["contenido"]["usuario"] == filtros["usuario"])
            and (not filtros.get("agente") or filtros["agente"] in f["contenido"]["agente"])
        ]
        pagina = filas[:limite]
        siguiente = pagina[-1]["id"] if len(filas) > limite else None
        return {"filas": [vista_fila(f) for f in pagina], "siguiente_id": siguiente}

    def verificar(self) -> dict[str, Any]:
        rota = verificar_cadena(self._filas)
        return {
            "integra": rota is None,
            "filas_revisadas": len(self._filas),
            "fila_rota": None if rota is None else {"id": rota.id, "motivo": rota.motivo},
            "verificado_en": _ahora(),
        }

    def exportar(self) -> bytes:
        lineas = [json.dumps(f, ensure_ascii=False, default=str) for f in self._filas]
        return ("\n".join(lineas) + "\n").encode("utf-8")


def vista_fila(fila: dict[str, Any]) -> dict[str, Any]:
    """Una fila cruda de la cadena con la forma que devuelve `GET /auditoria`."""
    contenido = fila["contenido"]
    decision = contenido.get("decision") or {}
    return {
        "id": fila.get("id"),
        **{
            clave: contenido.get(clave)
            for clave in (
                "fecha",
                "run_id",
                "usuario",
                "agente",
                "actuando_por",
                "herramienta",
                "entrada_resumen",
                "salida_resumen",
            )
        },
        "permitida": decision.get("permitida"),
        "codigo": decision.get("codigo"),
        "mensaje": decision.get("mensaje"),
        "hash_anterior": fila.get("hash_anterior"),
        "hash": fila.get("hash"),
    }


def backend_para(usuario: Usuario, sesion: MutableMapping[str, Any]) -> Backend:
    """API con el token; en modo local, el ejemplo que vive en la sesión de Streamlit."""
    if sin_login() or not usuario.token:
        if "e7_ejemplo" not in sesion:
            sesion["e7_ejemplo"] = BackendEjemplo(usuario.id)
        return sesion["e7_ejemplo"]
    return BackendAPI(ClienteAPI(usuario.token))


def fecha_corta(iso: str | None) -> str:
    """'2026-12-01T13:03:00+00:00' → '2026-12-01 13:03'."""
    return (iso or "")[:16].replace("T", " ")


def nombre_agente(frase: str | None) -> str:
    """'agente copiloto actuando en nombre de usuario ana' → 'Copiloto' (el usuario va aparte)."""
    texto = (frase or "").strip()
    if texto.startswith("agente ") and " actuando en nombre de " in texto:
        texto = texto.removeprefix("agente ").split(" actuando en nombre de ")[0]
    return NOMBRE_AGENTE.get(texto, texto)


def tabla_bitacora(filas: list[dict[str, Any]]) -> pd.DataFrame:
    columnas = ["Fecha", "Usuario", "Agente", "Herramienta", "Decisión", "Entrada", "Hash"]
    return pd.DataFrame(
        [
            {
                "Fecha": fecha_corta(f.get("fecha")),
                "Usuario": f.get("usuario") or "",
                "Agente": nombre_agente(f.get("agente")),
                "Herramienta": f.get("herramienta") or "",
                "Decisión": "permitida"
                if f.get("permitida")
                else f"negada ({f.get('codigo') or 'sin código'})",
                "Entrada": f.get("entrada_resumen") or "",
                "Hash": (f.get("hash") or "")[:19],
            }
            for f in filas
        ],
        columns=columnas,
    )
