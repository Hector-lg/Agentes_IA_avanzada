"""Servicio de presentaciones: corre el grafo E6 como trabajos y guarda su estado.

La API y el portal usan el mismo servicio. Cada trabajo tiene su carpeta en
``artefactos/presentaciones/{user_id}/{trabajo_id}/`` con el borrador, las
gráficas, las miniaturas, lo publicado y ``trabajo.json``. El grafo corre en un
hilo aparte porque la redacción con el LLM tarda minutos; quien llama consulta
el estado hasta que el trabajo llega a una pausa (``interrupt``) o termina.

La identidad viaja en ``config["configurable"]`` (ADR-10). Al reanudar una pausa
se usa el mismo ``thread_id`` con la identidad de quien decide: el grafo revisa
ahí el rol que pide la pausa.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from basecards.agentes.presentaciones.grafo import PresentacionesDependencies, construir_grafo
from basecards.herramientas.conversion import (
    SandboxRunner,
    documento_convertir,
    documento_miniaturas,
)
from basecards.herramientas.docx_reporte import reporte_docx_ensamblar
from basecards.herramientas.graficas import graficas_generar, metricas_esperadas
from basecards.herramientas.metricas import metricas_calcular
from basecards.herramientas.paquete import paquete_validar
from basecards.herramientas.pptx_ensamblar import pptx_ensamblar
from basecards.herramientas.sandbox import runner_desde_entorno
from basecards.herramientas.skills import (
    ResumenSkill,
    SkillError,
    raiz_skills,
    skill_derivar,
    skill_descartar_borrador,
    skill_formato_principal,
    skill_probar,
    skill_promover,
    skill_proponer_borrador,
    skill_validar,
    skills_listar,
    versionador_desde_entorno,
)
from basecards.herramientas.verificacion import documento_verificar_cifras
from basecards.modelo.config import ROOT
from basecards.presentaciones.bitacora import (
    BitacoraJSONL,
    RegistroDecision,
    RegistroDecisionCompuesto,
)
from basecards.presentaciones.deck_ejemplo import generar_deck_ejemplo

Redaccion = Literal["llm", "plantilla"]
Estado = Literal[
    "en_proceso",
    "aprobacion_publicacion",
    "aprobacion_skill",
    "publicado",
    "rechazado",
    "cambios_solicitados",
    "error",
]
ESTADOS_PAUSA = {"aprobacion_publicacion", "aprobacion_skill"}
ROL_DE_PAUSA = {"aprobacion_publicacion": "analista", "aprobacion_skill": "lider_riesgo"}
#: Etapas del grafo que el portal muestra en la barra de progreso, en orden.
PASOS: dict[str, str] = {
    "validar_skill": "Validando la skill",
    "validar_paquete": "Revisando el paquete de datos contra la skill",
    "proponer_skill": "Proponiendo una skill con los campos nuevos",
    "probar_skill": "Probando la skill propuesta",
    "preparar_aprobacion_skill": "Armando el documento de ejemplo",
    "interrupt_skill": "Esperando al líder de riesgo",
    "registrar_decision_skill": "Registrando la decisión de la skill",
    "promover_skill": "Aprobando y versionando la skill",
    "calcular_metricas": "Calculando métricas",
    "generar_grafica": "Generando gráficas",
    "preparar_secciones": "Preparando las secciones",
    "redactar_seccion": "Redactando las secciones",
    "ensamblar_pptx": "Ensamblando el documento",
    "verificar_cifras": "Verificando cada cifra del documento",
    "preparar_reintento": "Corrigiendo la redacción",
    "preparar_revision": "Preparando la revisión",
    "interrupt_publicacion": "Esperando tu aprobación",
    "registrar_decision_publicacion": "Registrando tu decisión",
    "publicar": "Publicando el archivo",
    "convertir_pdf": "Convirtiendo a PDF",
}
_ORDEN_PASOS = list(PASOS)
TRABAJO_RE = re.compile(r"^[0-9a-f]{32}$")
COHORTE_RE = re.compile(r"^(?:\d{6}|todas)$")
NUM_CTX_POR_DEFECTO = 16384
ESCRITURA_INTENTOS = 60
ESCRITURA_ESPERA_S = 0.05
LECTURA_INTENTOS = 20
#: Segundos sin actualizarse para dar por muerto un trabajo que este proceso no corre.
ESPERA_SIN_HILO_S = 120


class ServicioError(Exception):
    """Error del servicio con código estable y estado HTTP sugerido."""

    def __init__(self, codigo: str, mensaje: str, *, estado_http: int = 400) -> None:
        super().__init__(f"{codigo}: {mensaje}")
        self.codigo = codigo
        self.mensaje = mensaje
        self.estado_http = estado_http


@dataclass(frozen=True)
class Identidad:
    """Quién pide la acción. Sale del JWT (API) o de la sesión del portal."""

    user_id: str
    roles: tuple[str, ...]
    area: str

    def tiene(self, rol: str) -> bool:
        return rol in self.roles


SISTEMA = Identidad("svc-agente-presentaciones", ("sistema",), "plataforma")


@dataclass
class Trabajo:
    """Lo que el portal muestra de una corrida del grafo."""

    id: str
    user_id: str
    skill: str
    cohorte: str
    corte: str | None
    mob_min: int
    mob_max: int
    redaccion: Redaccion
    estado: Estado = "en_proceso"
    creado: str = ""
    actualizado: str = ""
    pendiente: dict[str, Any] | None = None
    verificacion: dict[str, Any] | None = None
    miniaturas: list[str] = field(default_factory=list)
    ruta_pptx: str | None = None
    ruta_salida: str | None = None
    ruta_pdf: str | None = None
    error: dict[str, Any] | None = None
    promocion: dict[str, Any] | None = None
    paso: str | None = None
    avance: float = 0.0
    decisiones: list[dict[str, Any]] = field(default_factory=list)

    def a_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)

    @classmethod
    def de_dict(cls, datos: Mapping[str, Any]) -> Trabajo:
        conocidos = {k: v for k, v in datos.items() if k in cls.__dataclass_fields__}
        return cls(**conocidos)


def _ahora() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Redacción de prueba (sin LLM)
# ---------------------------------------------------------------------------

_MARCADOR_DISPONIBLE = re.compile(r"^(\{\{m\.[^}]+\}\})\s*→", re.MULTILINE)


class RedactorPlantilla:
    """Sustituto del LLM para probar el portal sin Ollama.

    Devuelve texto fijo sin cifras y, cuando la sección lo admite, cita el
    primer marcador disponible tal cual. No calcula nada (RB-03): el valor lo
    pone ``pptx_ensamblar`` al sustituir el marcador. El deck queda marcado
    como de prueba en el trabajo (``redaccion = "plantilla"``).
    """

    def invoke(self, messages: Sequence[Any], **_kwargs: Any) -> Any:
        solicitud = str(getattr(messages[-1], "content", messages[-1]))
        encontrado = _MARCADOR_DISPONIBLE.search(solicitud)
        marcador = encontrado.group(1) if encontrado else None
        if "exactamente 4 líneas" in solicitud:
            titulo = "Texto de prueba: lo que muestra la gráfica"
            lineas = [
                f"El indicador principal cerró en {marcador}."
                if marcador
                else "La gráfica resume el comportamiento de las cohortes del corte.",
                "Texto generado sin LLM para revisar el flujo del portal.",
                "Genera de nuevo con el LLM para obtener el análisis real.",
            ]
            return SimpleNamespace(content="\n".join([titulo, *lineas]))
        if "exactamente 3 viñetas" in solicitud:
            primera = (
                f"El indicador clave del corte cerró en {marcador} según el cálculo del cubo."
                if marcador
                else "Revisa las cohortes con peor desempeño frente a lo esperado."
            )
            lineas = [
                primera,
                "Este texto es de prueba y no proviene del LLM de la plataforma.",
                "Confirma los hallazgos con el análisis completo antes de publicar.",
            ]
            return SimpleNamespace(content="\n".join(lineas))
        return SimpleNamespace(content="Texto de prueba generado sin LLM.")


def _fabrica_llm(redaccion: Redaccion) -> Callable[[int], Any]:
    if redaccion == "plantilla":
        return lambda _num_ctx: RedactorPlantilla()

    def crear(_num_ctx: int) -> Any:
        from basecards.plataforma.llm import crear_chat_model

        # Alguien espera el documento: entra a la cola como presentación, no en segundo plano.
        return crear_chat_model(prioridad="presentacion")

    return crear


# ---------------------------------------------------------------------------
# Servicio
# ---------------------------------------------------------------------------


def raiz_artefactos(raiz: Path | str | None = None) -> Path:
    """``BASECARDS_ARTEFACTOS_DIR`` o ``<repo>/artefactos/presentaciones``."""
    if raiz is not None:
        return Path(raiz).expanduser().resolve()
    entorno = os.environ.get("BASECARDS_ARTEFACTOS_DIR")
    if entorno:
        return Path(entorno).expanduser().resolve()
    return ROOT / "artefactos" / "presentaciones"


def _datos_del_corte(corte: str | None) -> str | None:
    """Parquet del corte ingerido (E1); si no hay, metricas_calcular usa su fuente."""
    if not corte:
        return None
    for nombre in ("base_cards.parquet", "base_cards.csv", "base_cards_sintetica.csv"):
        ruta = ROOT / "data" / "cortes" / corte / nombre
        if ruta.is_file():
            return str(ruta)
    return None


def _convertir_si_hay_sandbox(origen: str, destino: str, *, runner: Any = None) -> None:
    """Sin sandbox no hay PDF: se publica el .pptx y el trabajo lo indica."""
    if runner is None:
        return
    documento_convertir(origen, destino, runner=runner)


def dependencias_reales(
    redaccion: Redaccion,
    *,
    sandbox_runner: SandboxRunner | None = None,
    raiz_skills_dir: Path | None = None,
    bitacora: Path | None = None,
    registrador_decision: RegistroDecision | Callable[[Mapping[str, Any]], Any] | None = None,
) -> PresentacionesDependencies:
    """Las herramientas de ``basecards.herramientas`` con sus firmas públicas.

    Aprobar una skill la promueve en el catálogo real (``raiz_skills_dir``) y hace commit y
    etiqueta en su repositorio (RB-08).
    """
    registro = registrador_decision
    if registro is None and bitacora:
        registro = RegistroDecisionCompuesto(BitacoraJSONL(bitacora))
    registrar = None
    if registro is not None:
        registrar = registro.registrar if hasattr(registro, "registrar") else registro
    return PresentacionesDependencies(
        skill_validar=skill_validar,
        metricas_calcular=metricas_calcular,
        graficas_generar=graficas_generar,
        pptx_ensamblar=pptx_ensamblar,
        reporte_docx_ensamblar=reporte_docx_ensamblar,
        documento_verificar_cifras=documento_verificar_cifras,
        documento_convertir=_convertir_si_hay_sandbox,
        documento_miniaturas=documento_miniaturas,
        metricas_esperadas=metricas_esperadas,
        llm_factory=_fabrica_llm(redaccion),
        sandbox_runner=sandbox_runner,
        paquete_validar=paquete_validar,
        skill_proponer_borrador=partial(skill_proponer_borrador, raiz=raiz_skills_dir),
        skill_probar=skill_probar,
        skill_promover=partial(
            skill_promover,
            raiz=raiz_skills_dir,
            versionador=versionador_desde_entorno(raiz_skills_dir),
        ),
        skill_descartar=partial(skill_descartar_borrador, raiz=raiz_skills_dir),
        deck_ejemplo=generar_deck_ejemplo,
        registrar_decision=registrar,
    )


class ServicioPresentaciones:
    """Inicia, consulta y reanuda trabajos del grafo de presentaciones."""

    def __init__(
        self,
        *,
        raiz: Path | str | None = None,
        raiz_skills_dir: Path | str | None = None,
        checkpointer: Any = None,
        fabrica_dependencias: Callable[[Redaccion], PresentacionesDependencies] | None = None,
        sandbox_runner: SandboxRunner | None = None,
        ejecutor: Executor | None = None,
        num_ctx: int | None = None,
        registrador_auditoria: Callable[[Mapping[str, Any]], Any] | None = None,
        derivar_skill: Callable[..., Any] | None = None,
    ) -> None:
        self.raiz = raiz_artefactos(raiz)
        self.raiz_skills = raiz_skills(Path(raiz_skills_dir) if raiz_skills_dir else None)
        self._derivar = derivar_skill or partial(skill_derivar, raiz=self.raiz_skills)
        self.sandbox_runner = (
            sandbox_runner if sandbox_runner is not None else runner_desde_entorno(self.raiz)
        )
        self._checkpointer = checkpointer if checkpointer is not None else InMemorySaver()
        self._registrador_decision = RegistroDecisionCompuesto(
            BitacoraJSONL(self.raiz / "bitacora.jsonl"), registrador_auditoria
        )
        self._fabrica = fabrica_dependencias or (
            lambda modo: dependencias_reales(
                modo,
                sandbox_runner=self.sandbox_runner,
                raiz_skills_dir=self.raiz_skills,
                bitacora=self.raiz / "bitacora.jsonl",
                registrador_decision=self._registrador_decision,
            )
        )
        self._ejecutor = ejecutor or ThreadPoolExecutor(max_workers=2)
        self._num_ctx = num_ctx or _num_ctx_de_settings()
        self._grafos: dict[str, Any] = {}
        self._candado = threading.RLock()
        self._activos: set[str] = set()

    # -- grafo ------------------------------------------------------------

    def _grafo(self, redaccion: Redaccion) -> Any:
        with self._candado:
            if redaccion not in self._grafos:
                self._grafos[redaccion] = construir_grafo(
                    self._fabrica(redaccion),
                    checkpointer=self._checkpointer,
                    llm_num_ctx=self._num_ctx,
                )
            return self._grafos[redaccion]

    @staticmethod
    def _config(trabajo: Trabajo, quien: Identidad) -> dict[str, Any]:
        return {
            "configurable": {
                "thread_id": f"{trabajo.user_id}:{trabajo.id}:presentaciones",
                "user_id": quien.user_id,
                "roles": list(quien.roles),
                "area": quien.area,
                "propietario": trabajo.user_id,
            },
            "max_concurrency": 4,
        }

    # -- archivos ---------------------------------------------------------

    def _carpeta(self, user_id: str, trabajo_id: str) -> Path:
        if not TRABAJO_RE.fullmatch(trabajo_id):
            raise ServicioError("E-PRE-004", "trabajo no encontrado", estado_http=404)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}", user_id):
            raise ServicioError("E-PRE-001", f"user_id inválido '{user_id}'")
        return self.raiz / user_id / trabajo_id

    def _guardar(self, trabajo: Trabajo, *, intentos: int = ESCRITURA_INTENTOS) -> None:
        """Escribe ``trabajo.json`` de forma atómica.

        En Windows, ``replace`` falla con ``PermissionError`` mientras otro hilo (el portal,
        que consulta cada 2 s) tiene el archivo abierto. Se reintenta unos instantes en lugar
        de dejar el trabajo atorado en "en proceso".
        """
        trabajo.actualizado = _ahora()
        carpeta = self._carpeta(trabajo.user_id, trabajo.id)
        carpeta.mkdir(parents=True, exist_ok=True)
        temporal = carpeta / f"trabajo.json.{uuid.uuid4().hex[:8]}.tmp"
        temporal.write_text(
            json.dumps(trabajo.a_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        try:
            for intento in range(intentos):
                try:
                    os.replace(temporal, carpeta / "trabajo.json")
                    return
                except PermissionError:
                    if intento == intentos - 1:
                        raise
                    time.sleep(ESCRITURA_ESPERA_S)
        finally:
            temporal.unlink(missing_ok=True)

    def _leer(self, archivo: Path) -> Trabajo | None:
        for intento in range(LECTURA_INTENTOS):
            try:
                return Trabajo.de_dict(json.loads(archivo.read_text(encoding="utf-8")))
            except PermissionError:
                # Se está reemplazando justo ahora: un instante después ya está.
                time.sleep(ESCRITURA_ESPERA_S)
            except FileNotFoundError:
                return None
            except (OSError, ValueError, TypeError):
                return None
        return None

    def _sin_atorar(self, trabajo: Trabajo) -> Trabajo:
        """Un trabajo "en proceso" que ya nadie corre pasa a error en lugar de girar sin fin.

        Pasa si el proceso se reinició a media corrida o si el hilo murió. Se espera un rato
        desde la última actualización por si lo corre otro proceso del mismo servicio.
        """
        if trabajo.estado != "en_proceso" or trabajo.id in self._activos:
            return trabajo
        try:
            ultima = datetime.fromisoformat(trabajo.actualizado)
        except ValueError:
            return trabajo
        if (datetime.now(UTC) - ultima).total_seconds() < ESPERA_SIN_HILO_S:
            return trabajo
        with self._candado:
            if trabajo.id in self._activos:
                return trabajo
            trabajo.estado = "error"
            trabajo.error = {
                "codigo": "E-PRE-007",
                "mensaje": "el trabajo se interrumpió (por ejemplo, al reiniciar el portal); "
                "genéralo de nuevo",
                "origen": "servicio",
                "reintentable": True,
            }
            self._guardar(trabajo)
        return trabajo

    def _buscar(self, trabajo_id: str) -> Trabajo:
        if not TRABAJO_RE.fullmatch(trabajo_id):
            raise ServicioError("E-PRE-004", "trabajo no encontrado", estado_http=404)
        for archivo in self.raiz.glob(f"*/{trabajo_id}/trabajo.json"):
            trabajo = self._leer(archivo)
            if trabajo is not None:
                return trabajo
        raise ServicioError("E-PRE-004", "trabajo no encontrado", estado_http=404)

    # -- API pública --------------------------------------------------------

    def skills(self) -> list[ResumenSkill]:
        """Skills aprobadas y válidas que el usuario puede elegir."""
        return [s for s in skills_listar(self.raiz_skills) if s.valido]

    def iniciar(
        self,
        quien: Identidad,
        *,
        skill: str,
        cohorte: str,
        corte: str | None,
        mob_min: int,
        mob_max: int,
        redaccion: Redaccion = "llm",
        presentado_por: str | None = None,
    ) -> Trabajo:
        """Crea el trabajo y lanza el grafo en segundo plano."""
        if not quien.tiene("analista"):
            raise ServicioError(
                "E-AUT-001", "generar una presentación requiere el rol analista", estado_http=403
            )
        if not COHORTE_RE.fullmatch(cohorte):
            raise ServicioError("E-PRE-002", "cohorte debe ser AAAAMM o 'todas'")
        if corte is not None and not re.fullmatch(r"\d{6}", corte):
            raise ServicioError("E-PRE-002", "corte debe ser AAAAMM")
        if not 0 <= mob_min <= mob_max:
            raise ServicioError("E-PRE-002", "rango de MOB inválido")
        if redaccion not in ("llm", "plantilla"):
            raise ServicioError("E-PRE-002", "redaccion debe ser 'llm' o 'plantilla'")
        disponible = {s.nombre: s for s in self.skills()}
        if skill not in disponible:
            raise ServicioError("E-PRE-003", f"skill '{skill}' no disponible", estado_http=404)
        return self._lanzar(
            quien,
            skill=skill,
            entrada_skill={"ruta": disponible[skill].ruta, "origen": "aprobadas"},
            cohorte=cohorte,
            corte=corte,
            mob_min=mob_min,
            mob_max=mob_max,
            redaccion=redaccion,
            presentado_por=presentado_por,
        )

    def solicitar_skill(
        self,
        quien: Identidad,
        *,
        base: str,
        nombre: str,
        motivo: str,
        formato: Literal["pptx", "docx"] | None = None,
        cohorte: str = "todas",
        corte: str | None = None,
        mob_min: int = 0,
        mob_max: int = 12,
        redaccion: Redaccion = "llm",
        presentado_por: str | None = None,
    ) -> Trabajo:
        """Pide una skill nueva a partir de una aprobada y la manda a aprobar.

        Crea el borrador con ``skill_derivar`` y corre el flujo de siempre con él: pruebas,
        deck de ejemplo, aprobación del ``lider_riesgo`` (S-09) y, si la aprueba, promoción y
        el documento con la skill nueva, que vuelve al analista para publicarlo.
        """
        if not quien.tiene("analista"):
            raise ServicioError(
                "E-AUT-001", "pedir una skill requiere el rol analista", estado_http=403
            )
        self._validar_parametros(cohorte, corte, mob_min, mob_max, redaccion)
        if base not in {s.nombre for s in self.skills()}:
            raise ServicioError("E-PRE-003", f"skill '{base}' no disponible", estado_http=404)
        try:
            borrador = self._derivar(
                base, nombre.strip().lower(), quien.user_id, motivo=motivo, formato=formato
            )
        except SkillError as exc:
            conflicto = exc.codigo in {"E-SKL-071", "E-SKL-077"}
            raise ServicioError(
                exc.codigo, exc.mensaje, estado_http=409 if conflicto else 400
            ) from exc
        if not borrador.validacion.get("valido"):
            codigos = [h.get("codigo") for h in borrador.validacion.get("errores") or []]
            raise ServicioError("E-SKL-081", f"la skill pedida no valida: {codigos}")
        return self._lanzar(
            quien,
            skill=borrador.nombre,
            entrada_skill={
                "ruta": borrador.ruta,
                "nombre": borrador.nombre,
                "origen": "borradores",
                "version": borrador.version,
                "motivo": borrador.motivo,
                "diff": borrador.diff,
                "requiere_aprobacion": True,
            },
            cohorte=cohorte,
            corte=corte,
            mob_min=mob_min,
            mob_max=mob_max,
            redaccion=redaccion,
            presentado_por=presentado_por,
        )

    @staticmethod
    def _validar_parametros(
        cohorte: str, corte: str | None, mob_min: int, mob_max: int, redaccion: str
    ) -> None:
        if not COHORTE_RE.fullmatch(cohorte):
            raise ServicioError("E-PRE-002", "cohorte debe ser AAAAMM o 'todas'")
        if corte is not None and not re.fullmatch(r"\d{6}", corte):
            raise ServicioError("E-PRE-002", "corte debe ser AAAAMM")
        if not 0 <= mob_min <= mob_max:
            raise ServicioError("E-PRE-002", "rango de MOB inválido")
        if redaccion not in ("llm", "plantilla"):
            raise ServicioError("E-PRE-002", "redaccion debe ser 'llm' o 'plantilla'")

    def _lanzar(
        self,
        quien: Identidad,
        *,
        skill: str,
        entrada_skill: dict[str, Any],
        cohorte: str,
        corte: str | None,
        mob_min: int,
        mob_max: int,
        redaccion: Redaccion,
        presentado_por: str | None = None,
    ) -> Trabajo:
        trabajo = Trabajo(
            id=uuid.uuid4().hex,
            user_id=quien.user_id,
            skill=skill,
            cohorte=cohorte,
            corte=corte,
            mob_min=mob_min,
            mob_max=mob_max,
            redaccion=redaccion,
            creado=_ahora(),
        )
        carpeta = self._carpeta(trabajo.user_id, trabajo.id)
        nombre = f"{skill}_{corte or cohorte}"
        # .pptx o .docx según la skill: el grafo elige el ensamblador por la extensión.
        formato = skill_formato_principal(entrada_skill["ruta"])
        entrada = {
            "skill": entrada_skill,
            "cohorte": cohorte,
            "corte": corte,
            "mob_min": mob_min,
            "mob_max": mob_max,
            "datos": _datos_del_corte(corte),
            "ruta_pptx": str(carpeta / "borrador" / f"{nombre}_borrador.{formato}"),
            "ruta_salida": str(carpeta / "publicado" / f"{nombre}.{formato}"),
            "ruta_pdf": str(carpeta / "publicado" / f"{nombre}.pdf"),
            "solicitar_miniaturas": self.sandbox_runner is not None,
            "llm_num_ctx": self._num_ctx,
            "presentado_por": (presentado_por or "").strip()[:80] or None,
        }
        trabajo.ruta_pptx = entrada["ruta_pptx"]
        self._guardar(trabajo)
        self._activos.add(trabajo.id)
        self._ejecutor.submit(self._correr, trabajo.id, entrada, quien)
        return trabajo

    def listar(self, quien: Identidad) -> list[Trabajo]:
        """Los trabajos propios y, para ``lider_riesgo``, los que esperan su aprobación."""
        self.vencer_pendientes()
        trabajos = []
        for archivo in self.raiz.glob("*/*/trabajo.json"):
            trabajo = self._leer(archivo)
            if trabajo is None:
                continue
            trabajo = self._sin_atorar(trabajo)
            propio = trabajo.user_id == quien.user_id
            revisa = quien.tiene("lider_riesgo") and trabajo.estado == "aprobacion_skill"
            if propio or revisa:
                trabajos.append(trabajo)
        return sorted(trabajos, key=lambda t: t.creado, reverse=True)

    def obtener(self, quien: Identidad, trabajo_id: str) -> Trabajo:
        """El trabajo si es del usuario o si espera su aprobación; si no, 404."""
        trabajo = self._sin_atorar(self._buscar(trabajo_id))
        propio = trabajo.user_id == quien.user_id
        revisa = quien.tiene("lider_riesgo") and trabajo.estado == "aprobacion_skill"
        if not (propio or revisa):
            # 404 y no 403: no se revela si existe el trabajo de otro usuario.
            raise ServicioError("E-PRE-004", "trabajo no encontrado", estado_http=404)
        return trabajo

    def archivo(self, quien: Identidad, trabajo_id: str, formato: str) -> Path:
        """Ruta del .pptx (publicado o borrador) o del .pdf del trabajo."""
        trabajo = self.obtener(quien, trabajo_id)
        if formato == "ejemplo":
            deck = (trabajo.pendiente or {}).get("deck_ejemplo") or {}
            candidatos = [deck.get("ruta")]
        elif formato == "pdf":
            candidatos = [trabajo.ruta_pdf]
        elif formato in {"pptx", "documento"}:
            candidatos = [trabajo.ruta_salida, trabajo.ruta_pptx]
        else:
            raise ServicioError("E-PRE-002", "formato debe ser pptx, pdf o ejemplo")
        for candidato in candidatos:
            if candidato and Path(candidato).is_file():
                return self._dentro(trabajo, Path(candidato))
        raise ServicioError("E-PRE-005", f"el trabajo no tiene {formato}", estado_http=404)

    def miniatura(self, quien: Identidad, trabajo_id: str, indice: int) -> Path:
        trabajo = self.obtener(quien, trabajo_id)
        if not 0 <= indice < len(trabajo.miniaturas):
            raise ServicioError("E-PRE-005", "miniatura no encontrada", estado_http=404)
        return self._dentro(trabajo, Path(trabajo.miniaturas[indice]))

    def _dentro(self, trabajo: Trabajo, ruta: Path) -> Path:
        base = self._carpeta(trabajo.user_id, trabajo.id).resolve()
        resuelta = ruta.resolve()
        if not resuelta.is_relative_to(base) or not resuelta.is_file():
            raise ServicioError("E-PRE-005", "archivo no encontrado", estado_http=404)
        return resuelta

    def decidir(
        self,
        quien: Identidad,
        trabajo_id: str,
        *,
        decision: Literal["aprobar", "solicitar_cambios", "rechazar"],
        comentarios: str | None = None,
    ) -> Trabajo:
        """Reanuda la pausa pendiente con la decisión de quien tiene el rol."""
        trabajo = self.obtener(quien, trabajo_id)
        if trabajo.estado not in ESTADOS_PAUSA or trabajo.pendiente is None:
            raise ServicioError("E-PRE-006", "el trabajo no espera una decisión", estado_http=409)
        rol = ROL_DE_PAUSA[trabajo.estado]
        if not quien.tiene(rol):
            raise ServicioError(
                "E-AUT-001", f"esta decisión requiere el rol {rol}", estado_http=403
            )
        if trabajo.estado == "aprobacion_publicacion" and quien.user_id != trabajo.user_id:
            raise ServicioError(
                "E-AUT-003", "solo quien generó el archivo aprueba publicarlo", estado_http=403
            )
        if trabajo.estado == "aprobacion_skill" and quien.user_id == trabajo.user_id:
            raise ServicioError(
                "E-AUT-004", "quien propone la skill no puede aprobarla (S-09)", estado_http=403
            )
        if decision not in ("aprobar", "solicitar_cambios", "rechazar"):
            raise ServicioError("E-PRE-002", "decisión inválida")
        return self._reanudar(trabajo, quien, decision, comentarios)

    def _reanudar(
        self, trabajo: Trabajo, quien: Identidad, decision: str, comentarios: str | None
    ) -> Trabajo:
        respuesta = {
            "decision": decision,
            "aprobado": decision == "aprobar",
            "analista_id": quien.user_id,
            "aprobador_id": quien.user_id,
            "comentarios": (comentarios or "").strip() or None,
            "timestamp": _ahora(),
        }
        with self._candado:
            trabajo.decisiones.append({"tipo": trabajo.estado, **respuesta})
            trabajo.estado = "en_proceso"
            trabajo.pendiente = None
            self._guardar(trabajo)
        self._activos.add(trabajo.id)
        self._ejecutor.submit(self._correr, trabajo.id, Command(resume=respuesta), quien)
        return trabajo

    def vencer_pendientes(self, ahora: datetime | None = None) -> list[str]:
        """Marca como ``vencida`` la aprobación de skill que pasó su plazo sin respuesta.

        El grafo termina sin promover y aparta el borrador; la decisión queda en la bitácora
        a nombre de la cuenta del agente.
        """
        momento = ahora or datetime.now(UTC)
        vencidos = []
        for archivo in self.raiz.glob("*/*/trabajo.json"):
            trabajo = self._leer(archivo)
            if trabajo is None or trabajo.estado != "aprobacion_skill":
                continue
            vence = (trabajo.pendiente or {}).get("vence_en")
            try:
                plazo = datetime.fromisoformat(str(vence))
            except ValueError:
                continue
            if plazo.tzinfo is None:
                plazo = plazo.replace(tzinfo=UTC)
            if plazo <= momento:
                self._reanudar(trabajo, SISTEMA, "vencida", "Sin respuesta en el plazo")
                vencidos.append(trabajo.id)
        return vencidos

    # -- ejecución ----------------------------------------------------------

    def _correr(self, trabajo_id: str, entrada: Any, quien: Identidad) -> None:
        try:
            self._correr_grafo(trabajo_id, entrada, quien)
        finally:
            self._activos.discard(trabajo_id)

    def _correr_grafo(self, trabajo_id: str, entrada: Any, quien: Identidad) -> None:
        trabajo = self._buscar(trabajo_id)
        grafo = self._grafo(trabajo.redaccion)
        config = self._config(trabajo, quien)
        try:
            interrupciones: Any = None
            # stream en lugar de invoke: cada nodo terminado avanza la barra del portal.
            for actualizacion in grafo.stream(entrada, config=config, stream_mode="updates"):
                for nodo, valor in actualizacion.items():
                    if nodo == "__interrupt__":
                        interrupciones = valor
                    elif nodo in PASOS:
                        self._marcar_paso(trabajo, nodo)
            resultado = dict(grafo.get_state(config).values)
            if interrupciones:
                resultado["__interrupt__"] = list(interrupciones)
        except Exception as exc:  # noqa: BLE001 - el trabajo queda en error, no el proceso
            resultado = {"error": {"codigo": "E-GRA-001", "mensaje": str(exc), "origen": "grafo"}}
        with self._candado:
            self._actualizar(trabajo, resultado)
            self._guardar(trabajo)

    def _marcar_paso(self, trabajo: Trabajo, nodo: str) -> None:
        with self._candado:
            trabajo.paso = PASOS[nodo]
            trabajo.avance = max(trabajo.avance, (_ORDEN_PASOS.index(nodo) + 1) / len(PASOS))
            try:
                # La barra es solo informativa: si no se pudo escribir ahora, no detiene el flujo.
                self._guardar(trabajo, intentos=10)
            except OSError:
                return

    @staticmethod
    def _actualizar(trabajo: Trabajo, resultado: Mapping[str, Any]) -> None:
        trabajo.verificacion = resultado.get("verificacion") or trabajo.verificacion
        trabajo.miniaturas = list(resultado.get("miniaturas") or trabajo.miniaturas)
        trabajo.promocion = resultado.get("promocion_skill") or trabajo.promocion
        trabajo.ruta_pptx = resultado.get("ruta_pptx") or trabajo.ruta_pptx
        interrupciones = resultado.get("__interrupt__") or []
        if interrupciones:
            pendiente = dict(getattr(interrupciones[0], "value", {}) or {})
            trabajo.pendiente = pendiente
            trabajo.estado = (
                "aprobacion_skill"
                if pendiente.get("tipo") == "aprobacion_skill"
                else "aprobacion_publicacion"
            )
            return
        trabajo.pendiente = None
        if resultado.get("error"):
            trabajo.estado = "error"
            trabajo.error = dict(resultado["error"])
            return
        ultima = trabajo.decisiones[-1] if trabajo.decisiones else {}
        if resultado.get("aprobado") and resultado.get("ruta_salida"):
            trabajo.estado = "publicado"
            trabajo.ruta_salida = resultado["ruta_salida"]
            pdf = resultado.get("ruta_pdf")
            trabajo.ruta_pdf = pdf if pdf and Path(pdf).is_file() else None
        elif ultima.get("decision") == "solicitar_cambios":
            trabajo.estado = "cambios_solicitados"
        else:
            trabajo.estado = "rechazado"


def _num_ctx_de_settings() -> int:
    try:
        from basecards.plataforma.config import obtener_settings

        return int(obtener_settings().llm_num_ctx or NUM_CTX_POR_DEFECTO)
    except Exception:  # noqa: BLE001 - sin .env válido se usa el valor por defecto
        return NUM_CTX_POR_DEFECTO


__all__ = [
    "ESTADOS_PAUSA",
    "Identidad",
    "RedactorPlantilla",
    "ServicioError",
    "ServicioPresentaciones",
    "Trabajo",
    "dependencias_reales",
    "raiz_artefactos",
]
