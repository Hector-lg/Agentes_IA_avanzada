"""Cómo habla la página E6 Documentos con el agente de presentaciones.

Con login, todo va a la API con el token del usuario (`/presentaciones`, RP-03): el portal no
corre el grafo ni ve rutas del servidor. En modo local (`PORTAL_SIN_LOGIN=1`, sin Keycloak ni
token) la página usa el mismo servicio dentro del proceso, con la identidad del usuario local.
Las dos variantes devuelven los mismos diccionarios (`basecards.api.rutas_presentaciones.vista`).
"""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Protocol

import streamlit as st

from basecards.api.rutas_presentaciones import vista
from basecards.portal.cliente import ClienteAPI, ErrorSesion
from basecards.portal.sesion import Usuario, sin_login
from basecards.presentaciones.servicio import Identidad, ServicioError, ServicioPresentaciones

ESTADOS = {
    "en_proceso": ("En proceso", "cielo"),
    "aprobacion_publicacion": ("Espera tu aprobación", "durazno"),
    "aprobacion_skill": ("Espera al líder de riesgo", "lila"),
    "publicado": ("Publicado", "menta"),
    "rechazado": ("Rechazado", "rosa"),
    "cambios_solicitados": ("Ajustes pedidos", "durazno"),
    "error": ("Error", "rosa"),
}
DECISIONES = {
    "aprobar": "Aprobar",
    "solicitar_cambios": "Pedir ajustes",
    "rechazar": "Rechazar",
}
# Valores con que la página abre cada skill (los mismos del flujo de prueba E2E).
DEFAULTS = {
    "seguimiento-cosechas": {"cohorte": "202401", "mob_min": 0, "mob_max": 6},
    "rentabilidad": {"cohorte": "todas", "mob_min": 12, "mob_max": 12},
}


class ErrorPresentaciones(Exception):
    """La acción no se pudo hacer; `str(e)` es el motivo para mostrarlo tal cual."""


class Backend(Protocol):
    def skills(self) -> list[dict[str, Any]]: ...

    def crear(self, solicitud: dict[str, Any]) -> dict[str, Any]: ...

    def listar(self) -> list[dict[str, Any]]: ...

    def obtener(self, trabajo_id: str) -> dict[str, Any]: ...

    def archivo(self, trabajo_id: str, formato: str) -> bytes: ...

    def miniatura(self, trabajo_id: str, indice: int) -> bytes: ...

    def decidir(self, trabajo_id: str, decision: str, comentarios: str | None) -> dict: ...

    def solicitar_skill(self, solicitud: dict[str, Any]) -> dict[str, Any]: ...


class BackendAPI:
    """`/presentaciones` de la API con el token del usuario."""

    def __init__(self, api: ClienteAPI) -> None:
        self.api = api

    def _json(self, metodo: str, ruta: str, **kwargs: Any) -> Any:
        respuesta = self.api.pedir(metodo, ruta, **kwargs)
        if respuesta.status_code >= 400:
            try:
                detalle = respuesta.json().get("detail")
            except ValueError:
                detalle = None
            raise ErrorPresentaciones(str(detalle or respuesta.reason_phrase))
        return respuesta

    def skills(self) -> list[dict[str, Any]]:
        return self._json("GET", "/presentaciones/skills").json()

    def crear(self, solicitud: dict[str, Any]) -> dict[str, Any]:
        return self._json("POST", "/presentaciones", json=solicitud).json()

    def solicitar_skill(self, solicitud: dict[str, Any]) -> dict[str, Any]:
        return self._json("POST", "/presentaciones/skills", json=solicitud).json()

    def listar(self) -> list[dict[str, Any]]:
        return self._json("GET", "/presentaciones").json()

    def obtener(self, trabajo_id: str) -> dict[str, Any]:
        return self._json("GET", f"/presentaciones/{trabajo_id}").json()

    def archivo(self, trabajo_id: str, formato: str) -> bytes:
        return self._json(
            "GET", f"/presentaciones/{trabajo_id}/archivo", params={"formato": formato}
        ).content

    def miniatura(self, trabajo_id: str, indice: int) -> bytes:
        return self._json("GET", f"/presentaciones/{trabajo_id}/miniaturas/{indice}").content

    def decidir(self, trabajo_id: str, decision: str, comentarios: str | None) -> dict:
        cuerpo = {"decision": decision, "comentarios": comentarios}
        return self._json("POST", f"/presentaciones/{trabajo_id}/decision", json=cuerpo).json()


class BackendLocal:
    """El servicio en el mismo proceso del portal (solo modo local)."""

    def __init__(self, servicio: ServicioPresentaciones, usuario: Usuario) -> None:
        self.servicio = servicio
        self.quien = Identidad(usuario.id, tuple(usuario.roles), usuario.area)

    def _llamar(self, funcion, *args: Any, **kwargs: Any) -> Any:
        try:
            return funcion(*args, **kwargs)
        except ServicioError as exc:
            raise ErrorPresentaciones(exc.mensaje) from exc

    def skills(self) -> list[dict[str, Any]]:
        return [
            {
                "nombre": s.nombre,
                "version": s.version,
                "descripcion": s.descripcion,
                "salidas": s.salidas,
            }
            for s in self.servicio.skills()
        ]

    def crear(self, solicitud: dict[str, Any]) -> dict[str, Any]:
        return vista(self._llamar(self.servicio.iniciar, self.quien, **solicitud))

    def solicitar_skill(self, solicitud: dict[str, Any]) -> dict[str, Any]:
        return vista(self._llamar(self.servicio.solicitar_skill, self.quien, **solicitud))

    def listar(self) -> list[dict[str, Any]]:
        return [vista(t) for t in self.servicio.listar(self.quien)]

    def obtener(self, trabajo_id: str) -> dict[str, Any]:
        return vista(self._llamar(self.servicio.obtener, self.quien, trabajo_id))

    def archivo(self, trabajo_id: str, formato: str) -> bytes:
        return self._llamar(self.servicio.archivo, self.quien, trabajo_id, formato).read_bytes()

    def miniatura(self, trabajo_id: str, indice: int) -> bytes:
        return self._llamar(self.servicio.miniatura, self.quien, trabajo_id, indice).read_bytes()

    def decidir(self, trabajo_id: str, decision: str, comentarios: str | None) -> dict:
        trabajo = self._llamar(
            self.servicio.decidir,
            self.quien,
            trabajo_id,
            decision=decision,
            comentarios=comentarios,
        )
        return vista(trabajo)


@st.cache_resource
def servicio_local() -> ServicioPresentaciones:
    """Un servicio por proceso del portal: guarda las pausas mientras el portal siga arriba."""
    return ServicioPresentaciones()


def backend_para(usuario: Usuario) -> Backend:
    """API con el token del usuario; en modo local, el servicio en el mismo proceso."""
    if sin_login():
        return BackendLocal(servicio_local(), usuario)
    return BackendAPI(ClienteAPI(usuario.token))


#: Tipo MIME por extensión, para los botones de descarga.
MIME = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
}


def redaccion_activa() -> str:
    """``llm`` siempre; ``PORTAL_REDACCION_PRUEBA=1`` usa el texto de prueba (solo desarrollo).

    No hay selector en la página: el empleado siempre recibe la redacción del LLM.
    """
    activa = os.environ.get("PORTAL_REDACCION_PRUEBA", "").strip().lower() in {"1", "true", "si"}
    return "plantilla" if activa else "llm"


def nombre_skill(skill: dict[str, Any]) -> str:
    """Cómo se ve una skill en el selector; las de reporte Word lo dicen."""
    base = f"{skill['nombre']} {skill.get('version') or ''}".strip()
    salidas = [s for s in skill.get("salidas") or [] if s in {"pptx", "docx"}]
    return f"{base} · reporte Word" if salidas[:1] == ["docx"] else base


def slug_skill(texto: str) -> str:
    """Nombre de una skill nueva tal como lo acepta la API (``^[a-z0-9][a-z0-9-]{1,63}$``).

    Minúsculas, sin acentos, y cualquier otro carácter (espacio, guion bajo, punto) se vuelve
    guion: ``Reporte_Cosechas Ganancias`` queda ``reporte-cosechas-ganancias``. Si no queda un
    nombre válido devuelve cadena vacía.
    """
    sin_acentos = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", sin_acentos.lower()).strip("-")[:64].rstrip("-")
    return slug if len(slug) >= 2 else ""


def extension(archivo: str | None) -> str:
    """``.pptx`` o ``.docx`` del archivo del trabajo (``.pptx`` si no se sabe)."""
    sufijo = Path(archivo or "").suffix.lower()
    return sufijo if sufijo in MIME else ".pptx"


def etiqueta(trabajo: dict[str, Any]) -> str:
    """Cómo se ve un trabajo en el selector: skill, cohorte, estado y hora."""
    estado = ESTADOS.get(trabajo["estado"], (trabajo["estado"], "gris"))[0]
    hora = str(trabajo.get("creado") or "")[:16].replace("T", " ")
    return f"{trabajo['skill']} · {trabajo['cohorte']} · {estado} · {hora}"


def puede_decidir(trabajo: dict[str, Any], usuario: Usuario) -> bool:
    """Publicar lo aprueba quien generó el archivo (analista); la skill, `lider_riesgo`."""
    if trabajo["estado"] == "aprobacion_publicacion":
        return trabajo["user_id"] == usuario.id and "analista" in usuario.roles
    if trabajo["estado"] == "aprobacion_skill":
        return "lider_riesgo" in usuario.roles
    return False


def filas_verificacion(verificacion: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Las cifras que no cuadraron, para la tabla del reporte."""
    return [
        {
            "Ubicación": d.get("ubicacion", ""),
            "Origen": d.get("origen", ""),
            "Esperado": d.get("esperado"),
            "Encontrado": d.get("encontrado"),
            "Marcador": d.get("marcador") or "",
        }
        for d in (verificacion or {}).get("detalle") or []
    ]


__all__ = [
    "DECISIONES",
    "DEFAULTS",
    "ESTADOS",
    "Backend",
    "BackendAPI",
    "BackendLocal",
    "ErrorPresentaciones",
    "ErrorSesion",
    "backend_para",
    "etiqueta",
    "filas_verificacion",
    "puede_decidir",
    "redaccion_activa",
    "servicio_local",
    "slug_skill",
]
