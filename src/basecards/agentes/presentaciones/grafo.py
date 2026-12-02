"""Grafo explícito del pipeline E6 de presentaciones.

El orden de negocio lo fija ``StateGraph``. Las herramientas existentes se
inyectan mediante ``PresentacionesDependencies`` para conservar sus contratos,
probar el flujo con mocks y evitar que el LLM controle el enrutamiento.
"""

from __future__ import annotations

import hashlib
import operator
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, is_dataclass
from pathlib import Path
from typing import Annotated, Any, TypedDict

import yaml
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from basecards.herramientas.cifras import cifras_esperadas
from basecards.herramientas.docx_reporte import cifras_esperadas_reporte
from basecards.herramientas.graficas import predicciones_son_de_prueba
from basecards.herramientas.pptx_ensamblar import leer_secciones_skill
from basecards.presentaciones.contexto_seccion import (
    etiquetas_skill,
    hechos_comparacion,
    hechos_seccion,
    marcadores_seccion,
    titulos_graficas,
)
from basecards.presentaciones.nodos.comun import (
    RunContext,
    obtener_run_contexto,
    propietario,
)
from basecards.presentaciones.nodos.comun import capturar_error as _capturar_error
from basecards.presentaciones.nodos.comun import error as _error
from basecards.presentaciones.nodos.proponer_skill import CUENTA_AGENTE, crear_nodos_skill
from basecards.presentaciones.nodos.redactar import RedaccionError, redactar_seccion


def _merge_error(
    anterior: dict[str, Any] | None,
    nuevo: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Permite que ramas paralelas devuelvan ``None`` sin conflicto."""
    return nuevo if nuevo is not None else anterior


class GraphState(TypedDict, total=False):
    """Estado serializable del pipeline de presentaciones."""

    skill: dict[str, Any] | str
    cohorte: str
    corte: str | None
    mob_min: int
    mob_max: int
    datos: str | None
    tabla: str | None
    ruta_pptx: str | None
    ruta_salida: str | None
    ruta_pdf: str | None
    metricas: dict[str, float | int]
    graficas: Annotated[list[dict[str, Any]], operator.add]
    tablas: dict[str, Any]
    secciones: list[dict[str, Any]]
    secciones_reintento: list[dict[str, Any]]
    secciones_redactadas: Annotated[list[dict[str, Any]], operator.add]
    verificacion: dict[str, Any] | None
    aprobado: bool | None
    aprobacion_skill: bool | None
    novedades: dict[str, Any] | None
    borrador_skill: dict[str, Any] | None
    prueba_skill: dict[str, Any] | None
    deck_ejemplo: dict[str, Any] | None
    solicitada_en: str | None
    vence_en: str | None
    decision_skill: dict[str, Any] | None
    promocion_skill: dict[str, Any] | None
    auditoria_skill: dict[str, Any] | None
    auditoria_publicacion: dict[str, Any] | None
    miniaturas: list[str]
    solicitar_miniaturas: bool
    intentos_redaccion: int
    llm_num_ctx: int
    # Nombre de quien presenta el documento (texto de portada, no identidad).
    presentado_por: str | None
    error: Annotated[dict[str, Any] | None, _merge_error]

    # Claves internas usadas por las cargas de Send.
    grafica_id: str
    seccion_actual: dict[str, Any]
    feedback_redaccion: str | None


Tool = Callable[..., Any]


@dataclass(frozen=True)
class PresentacionesDependencies:
    """Contratos de las herramientas usadas por el grafo.

    Todas las funciones reciben las mismas firmas públicas que las herramientas
    de ``basecards.herramientas``. Las dependencias se inyectan para probar el
    flujo con mocks y para que el LLM no controle el enrutamiento.
    """

    skill_validar: Tool
    metricas_calcular: Tool
    graficas_generar: Tool
    pptx_ensamblar: Tool
    documento_verificar_cifras: Tool
    documento_convertir: Tool
    documento_miniaturas: Tool | None = None
    publicar: Tool | None = None
    metricas_esperadas: Tool | None = None
    llm: Any | None = None
    llm_factory: Callable[[int], Any] | None = None
    sandbox_runner: Any | None = None
    # Propuesta y aprobación de skills (RB-07, RB-08). Sin paquete_validar no se buscan
    # novedades; sin skill_promover el grafo sigue con el borrador aprobado.
    paquete_validar: Tool | None = None
    skill_proponer_borrador: Tool | None = None
    skill_probar: Tool | None = None
    skill_promover: Tool | None = None
    skill_descartar: Tool | None = None
    deck_ejemplo: Tool | None = None
    registrar_decision: Tool | None = None
    plazo_aprobacion_horas: int = 72
    # Skills cuya salida principal es un reporte Word (``salidas: [docx, ...]``).
    reporte_docx_ensamblar: Tool | None = None
    reloj: Callable[[], Any] | None = None


def _skill_path(skill: dict[str, Any] | str) -> Path:
    ruta = skill.get("ruta") if isinstance(skill, dict) else skill
    if not isinstance(ruta, str) or not ruta.strip():
        raise ValueError("skill.ruta debe ser una ruta")
    return Path(ruta).expanduser().resolve()


def _skill_dict(skill: dict[str, Any] | str, ruta: Path) -> dict[str, Any]:
    if isinstance(skill, dict):
        return {**skill, "ruta": str(ruta)}
    return {"nombre": ruta.name, "ruta": str(ruta)}


def _resultado_valido(resultado: Any) -> bool:
    return bool(resultado.get("valido")) if isinstance(resultado, dict) else bool(resultado.valido)


def _resultado_dict(resultado: Any) -> dict[str, Any]:
    if isinstance(resultado, dict):
        return dict(resultado)
    if hasattr(resultado, "model_dump"):
        return resultado.model_dump(mode="json")
    if is_dataclass(resultado):
        return asdict(resultado)
    return {"valido": _resultado_valido(resultado)}


def _hash_template(ruta: Path) -> str | None:
    plantilla = ruta / "template.pptx"
    if not plantilla.is_file():
        return None
    return f"sha256:{hashlib.sha256(plantilla.read_bytes()).hexdigest()}"


def _skill_requiere_aprobacion(skill: dict[str, Any], ruta: Path) -> bool:
    if bool(skill.get("requiere_aprobacion")):
        return True
    if skill.get("origen") == "borradores":
        return True
    baseline = skill.get("baseline_aprobada")
    if not isinstance(baseline, dict):
        return False
    if (
        baseline.get("hash_contenido")
        and skill.get("hash_contenido")
        and baseline["hash_contenido"] != skill["hash_contenido"]
    ):
        return True
    hash_template = _hash_template(ruta)
    if baseline.get("hash_template") and hash_template != baseline["hash_template"]:
        return True
    return bool(baseline.get("version") and skill.get("version") != baseline["version"])


def _serializar_verificacion(resultado: Any) -> dict[str, Any]:
    if isinstance(resultado, dict):
        datos = dict(resultado)
    elif hasattr(resultado, "__dict__"):
        datos = dict(resultado.__dict__)
    else:
        datos = {"ok": bool(getattr(resultado, "ok", False))}
    detalle = datos.get("detalle", [])
    serializado = []
    for item in detalle:
        if isinstance(item, dict):
            serializado.append(dict(item))
        elif is_dataclass(item):
            serializado.append(asdict(item))
        else:
            serializado.append(
                {
                    "ubicacion": getattr(item, "ubicacion", ""),
                    "origen": getattr(item, "origen", "texto"),
                    "esperado": getattr(item, "esperado", None),
                    "encontrado": getattr(item, "encontrado", None),
                    "marcador": getattr(item, "marcador", None),
                }
            )
    datos["detalle"] = serializado
    datos["discrepancias"] = int(datos.get("discrepancias", len(serializado)) or len(serializado))
    datos["ok"] = datos["discrepancias"] == 0
    archivo = datos.get("archivo")
    if isinstance(archivo, Path):
        datos["archivo"] = str(archivo)
    return datos


def _metricas_resumen(metricas: dict[str, float | int]) -> dict[str, Any]:
    # El resumen conserva marcadores y valores deterministas, pero no datos del cubo.
    return {str(clave): valor for clave, valor in metricas.items()}


def _secciones_para_redactar(state: GraphState) -> list[dict[str, Any]]:
    reintento = state.get("secciones_reintento") or []
    return reintento or state.get("secciones", [])


def _es_reporte_docx(ruta: str | None) -> bool:
    """El borrador es un reporte Word: el servicio le pone ``.docx`` si la skill sale así."""
    return bool(ruta) and Path(str(ruta)).suffix.lower() == ".docx"


def _route_graficas(state: GraphState) -> list[Send]:
    ids = [
        seccion.recurso
        for seccion in leer_secciones_skill(_skill_path(state["skill"]))
        if seccion.tipo == "recurso"
    ]
    return [
        Send(
            "generar_grafica",
            {
                "grafica_id": grafica_id,
                "skill": state.get("skill"),
                "cohorte": state.get("cohorte"),
                "metricas": state.get("metricas", {}),
                "datos": state.get("datos"),
                "tabla": state.get("tabla"),
                "ruta_pptx": state.get("ruta_pptx"),
            },
        )
        for grafica_id in ids
    ]


def _route_redaccion(state: GraphState) -> list[Send]:
    ruta = _skill_path(state["skill"])
    sends = []
    for seccion in _secciones_para_redactar(state):
        if seccion.get("tipo") == "portada":
            continue  # título y fecha los pone el código, sin LLM
        recurso = seccion.get("recurso") if seccion.get("tipo") == "recurso" else None
        marcadores = marcadores_seccion(ruta, recurso, state.get("metricas", {}))
        permite = seccion.get("id") != "siguientes_pasos" and bool(marcadores or not recurso)
        objetivo = seccion.get("objetivo", "")
        if seccion.get("tipo") == "cierre":
            objetivo += " Cada viñeta es una acción concreta y empieza con un verbo."
        if seccion.get("tipo") == "texto":
            objetivo += (
                " Escribe cada cifra solo con un marcador de la lista; si no hay marcador para"
                " algo, descríbelo con palabras (varios, pocos, la mayoría), nunca con números."
            )
        sends.append(
            Send(
                "redactar_seccion",
                {
                    "seccion_actual": {
                        **seccion,
                        "objetivo": objetivo,
                        "forma": "analisis" if recurso else "vinetas",
                        "hechos": []
                        if seccion.get("id") == "siguientes_pasos"
                        else hechos_seccion(
                            recurso, state.get("graficas", []), titulos_graficas(ruta)
                        )
                        + hechos_comparacion(ruta, recurso, state.get("metricas", {})),
                        "etiquetas": etiquetas_skill(ruta),
                        "permite_marcadores": permite,
                    },
                    "metricas": marcadores,
                    "feedback_redaccion": state.get("feedback_redaccion"),
                },
            )
        )
    return sends


def _section_id_from_location(ubicacion: str, secciones: list[dict[str, Any]]) -> str | None:
    match = re.search(r"diapositiva\s+(\d+)", ubicacion, re.IGNORECASE)
    if match:
        indice = int(match.group(1)) - 1
        ordenadas = sorted(secciones, key=lambda item: int(item.get("orden", 0)))
        if 0 <= indice < len(ordenadas):
            return str(ordenadas[indice].get("id"))
    return None


def _corte(state: GraphState) -> str | None:
    cohorte = state["cohorte"]
    return state.get("corte") or (None if cohorte == "todas" else cohorte)


def _titulo_skill(ruta: Path) -> str:
    for linea in (ruta / "SKILL.md").read_text(encoding="utf-8").splitlines():
        if linea.startswith("# "):
            return linea[2:].strip()
    return ruta.name


def _nota_de_banda(ruta: Path, recurso: str) -> str | None:
    """Explica de dónde sale la banda esperada que se muestra."""
    definicion = (yaml.safe_load((ruta / "charts.yaml").read_text(encoding="utf-8")) or {}).get(
        "graficas", {}
    )
    grafica = definicion.get(recurso, {})
    usa_modelo = grafica.get("origen") == "modelo_curva_esperada" or any(
        serie.get("banda") for serie in grafica.get("series", [])
    )
    if not usa_modelo:
        return None
    if predicciones_son_de_prueba():
        return "Banda esperada de prueba (mock): no proviene del modelo."
    if grafica.get("tipo") == "tabla":
        return "Solo segmentos con exposición suficiente; las mayores desviaciones primero."
    return "Banda esperada del modelo, promediada por exposición entre segmentos (aproximada)."


def _contenido_desde_redaccion(state: GraphState) -> dict[str, dict[str, Any]]:
    ultimas: dict[str, str] = {}
    for item in state.get("secciones_redactadas", []):
        if item.get("id"):
            ultimas[str(item["id"])] = str(item.get("texto", "")).strip()

    ruta = _skill_path(state["skill"])
    contenido: dict[str, dict[str, Any]] = {}
    for seccion in state.get("secciones", []):
        identificador = str(seccion["id"])
        if seccion["tipo"] == "portada":
            valor: dict[str, Any] = {"titulo": _titulo_skill(ruta)}
            subtitulo = [
                f"Corte {_corte(state)}" if _corte(state) else "",
                f"Presenta: {state['presentado_por']}" if state.get("presentado_por") else "",
            ]
            if any(subtitulo):
                valor["subtitulo"] = " · ".join(parte for parte in subtitulo if parte)
        elif identificador not in ultimas:
            continue
        elif seccion["tipo"] in {"resumen", "cierre", "texto"}:
            valor = {"titulo": seccion["titulo"], "vinetas": ultimas[identificador].splitlines()}
        else:
            titulo, *vinetas = ultimas[identificador].splitlines() or [""]
            valor = {"titulo": titulo}
            if vinetas:
                valor["vinetas"] = vinetas
            nota = _nota_de_banda(ruta, identificador)
            if nota:
                valor["nota"] = nota
        contenido[identificador] = valor
    return contenido


def _graficas_y_tablas(state: GraphState) -> tuple[dict[str, Any], dict[str, Any]]:
    graficas: dict[str, Any] = {}
    tablas = dict(state.get("tablas", {}))
    for resultado in state.get("graficas", []):
        identificador = resultado.get("grafica_id")
        datos = resultado.get("datos")
        if not identificador:
            continue
        if isinstance(datos, dict) and "tabla" in datos:
            tablas[str(identificador)] = datos["tabla"]
        else:
            graficas[str(identificador)] = datos
    return graficas, tablas


def _default_publicar(origen: str, destino: str) -> str:
    fuente = Path(origen).expanduser().resolve()
    salida = Path(destino).expanduser().resolve()
    if not fuente.is_file():
        raise FileNotFoundError(f"no existe el borrador {fuente}")
    salida.parent.mkdir(parents=True, exist_ok=True)
    fuente.replace(salida)
    return str(salida)


def _seguir_si_no_hay_error(siguiente: str) -> Callable[[GraphState], str]:
    """Ningún paso fallido puede llegar a la revisión del analista."""

    def ruta(state: GraphState) -> str:
        return "error" if state.get("error") else siguiente

    return ruta


def _route_after_verificacion(state: GraphState) -> str:
    if state.get("error"):
        return "error"
    verificacion = state.get("verificacion") or {}
    discrepancias = int(verificacion.get("discrepancias", 0) or 0)
    if discrepancias == 0:
        return "preparar_revision"
    detalle = verificacion.get("detalle", [])
    origenes = {str(item.get("origen", "")) for item in detalle if isinstance(item, dict)}
    if origenes and origenes <= {"texto"} and state.get("intentos_redaccion", 0) < 2:
        return "preparar_reintento"
    return "error"


def construir_grafo(
    dependencias: PresentacionesDependencies,
    *,
    checkpointer: Any = None,
    llm_num_ctx: int = 16384,
) -> Any:
    """Construye y compila el grafo de presentaciones.

    El checkpointer se inyecta para que producción use Postgres y las pruebas
    usen ``InMemorySaver`` sin cambiar el grafo.
    """

    def validar_skill(state: GraphState, config: RunnableConfig) -> dict[str, Any]:
        try:
            ruta = _skill_path(state["skill"])
            resultado = dependencias.skill_validar(ruta)
            resultado_serializado = _resultado_dict(resultado)
            if not _resultado_valido(resultado):
                hallazgos = resultado_serializado.get("errores", [])
                mensaje = f"la skill no valida: {hallazgos}"
                return {"error": _error("E-SKL-001", mensaje, "validar_skill")}
            skill = _skill_dict(state["skill"], ruta)
            skill.update(
                {
                    "version": resultado_serializado.get("version"),
                    "validacion": resultado_serializado,
                    "requiere_aprobacion": _skill_requiere_aprobacion(skill, ruta),
                }
            )
            if skill.get("origen") == "borradores":
                obtener_run_contexto(config)
            return {"skill": skill, "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "validar_skill")}

    nodos_skill = crear_nodos_skill(dependencias)

    def ruta_despues_validar(state: GraphState) -> str:
        if state.get("error"):
            return "error"
        if isinstance(state.get("skill"), dict) and state["skill"].get("requiere_aprobacion"):
            return "probar_skill"
        return "validar_paquete"

    def calcular_metricas(state: GraphState) -> dict[str, Any]:
        try:
            ruta = _skill_path(state["skill"])
            metricas = dependencias.metricas_calcular(
                ruta,
                state["cohorte"],
                state["mob_min"],
                state["mob_max"],
                datos=state.get("datos"),
                tabla=state.get("tabla"),
            )
            metricas = dict(metricas)
            if dependencias.metricas_esperadas is not None:
                metricas.update(dependencias.metricas_esperadas(ruta, state["cohorte"]))
            return {"metricas": metricas, "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "calcular_metricas")}

    def generar_grafica(state: GraphState) -> dict[str, Any]:
        try:
            ruta = _skill_path(state["skill"])
            grafica_id = state["grafica_id"]
            ruta_pptx = state.get("ruta_pptx")
            salida_dir = Path(ruta_pptx).parent / "graficas" if ruta_pptx else None
            datos = dependencias.graficas_generar(
                skill_ruta=ruta,
                grafica_id=grafica_id,
                cohorte=state["cohorte"],
                metricas=state.get("metricas", {}),
                datos=state.get("datos"),
                tabla=state.get("tabla"),
                salida_dir=salida_dir,
            )
            return {"graficas": [{"grafica_id": grafica_id, "datos": datos}], "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "generar_graficas")}

    def preparar_secciones(state: GraphState) -> dict[str, Any]:
        try:
            declaradas = leer_secciones_skill(_skill_path(state["skill"]))
            secciones = [
                {
                    "id": seccion.clave,
                    "tipo": seccion.tipo,
                    "titulo": seccion.titulo,
                    "orden": orden,
                    "objetivo": seccion.objetivo,
                    "recurso": seccion.recurso,
                }
                for orden, seccion in enumerate(declaradas, start=1)
            ]
            return {"secciones": secciones, "secciones_reintento": [], "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "preparar_secciones")}

    def redactar_worker(state: GraphState) -> dict[str, Any]:
        seccion = state.get("seccion_actual", {})
        try:
            if dependencias.llm_factory is not None:
                llm = dependencias.llm_factory(state.get("llm_num_ctx", llm_num_ctx))
            else:
                llm = dependencias.llm
            if llm is None:
                raise RuntimeError("no se inyectó un LLM para redactar_seccion")
            texto = redactar_seccion(
                str(seccion.get("objetivo", "")),
                state.get("metricas", {}),
                llm=llm,
                num_ctx=state.get("llm_num_ctx", llm_num_ctx),
                forma=str(seccion.get("forma", "libre")),
                hechos=seccion.get("hechos", ()),
                etiquetas=seccion.get("etiquetas", ()),
                permite_marcadores=bool(seccion.get("permite_marcadores", True)),
            )
            return {
                "secciones_redactadas": [{"id": seccion.get("id"), "texto": texto}],
                "error": None,
            }
        except RedaccionError as exc:
            return {"error": _error(exc.codigo, exc.mensaje, "redactar_seccion")}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "redactar_seccion")}

    def ensamblar_pptx(state: GraphState) -> dict[str, Any]:
        try:
            ruta_skill = _skill_path(state["skill"])
            ruta_pptx = state.get("ruta_pptx")
            if not ruta_pptx:
                raise ValueError("falta ruta_pptx para el borrador")
            graficas, tablas = _graficas_y_tablas(state)
            contenido = _contenido_desde_redaccion(state)
            ensamblar = dependencias.pptx_ensamblar
            if _es_reporte_docx(ruta_pptx):
                if dependencias.reporte_docx_ensamblar is None:
                    raise ValueError("la skill sale en .docx y no hay ensamblador de reportes")
                ensamblar = dependencias.reporte_docx_ensamblar
            salida = ensamblar(
                ruta_skill,
                ruta_pptx,
                metricas=state.get("metricas", {}),
                contenido=contenido,
                graficas=graficas,
                tablas=tablas,
                corte=_corte(state),
            )
            return {"ruta_pptx": str(salida), "tablas": tablas, "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "ensamblar_pptx")}

    def verificar_cifras(state: GraphState) -> dict[str, Any]:
        try:
            graficas, tablas = _graficas_y_tablas(state)
            esperar = (
                cifras_esperadas_reporte
                if _es_reporte_docx(state.get("ruta_pptx"))
                else cifras_esperadas
            )
            esperadas, etiquetas = esperar(
                _skill_path(state["skill"]),
                metricas=state.get("metricas", {}),
                contenido=_contenido_desde_redaccion(state),
                graficas=graficas,
                tablas=tablas,
            )
            if state.get("presentado_por"):
                etiquetas = (*etiquetas, str(state["presentado_por"]))
            resultado = dependencias.documento_verificar_cifras(
                state["ruta_pptx"],
                esperadas or state.get("metricas", {}),
                etiquetas=etiquetas,
            )
            verificacion = _serializar_verificacion(resultado)
            discrepancias = int(verificacion.get("discrepancias", 0) or 0)
            origenes = {
                str(item.get("origen", ""))
                for item in verificacion.get("detalle", [])
                if isinstance(item, dict)
            }
            error = None
            if discrepancias and not (origenes <= {"texto"}):
                error = _error(
                    "E-GRA-002",
                    "hay discrepancias en tabla, celda o gráfica",
                    "verificar_cifras",
                )
            elif discrepancias and state.get("intentos_redaccion", 0) >= 2:
                error = _error(
                    "E-RED-002",
                    "persisten discrepancias de texto después de dos reintentos",
                    "verificar_cifras",
                )
            return {"verificacion": verificacion, "error": error}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "verificar_cifras")}

    def preparar_reintento(state: GraphState) -> dict[str, Any]:
        verificacion = state.get("verificacion") or {}
        ids: set[str] = set()
        for item in verificacion.get("detalle", []):
            if isinstance(item, dict):
                identificador = _section_id_from_location(
                    str(item.get("ubicacion", "")), state.get("secciones", [])
                )
                if identificador:
                    ids.add(identificador)
        objetivo = state.get("secciones", [])
        seleccionadas = [item for item in objetivo if not ids or item.get("id") in ids]
        feedback = "; ".join(
            str(item.get("ubicacion", "")) for item in verificacion.get("detalle", [])
        )
        return {
            "secciones_reintento": seleccionadas,
            "feedback_redaccion": feedback or "revisa las cifras del texto",
            "intentos_redaccion": state.get("intentos_redaccion", 0) + 1,
            "error": None,
        }

    def preparar_revision(state: GraphState) -> dict[str, Any]:
        if not state.get("solicitar_miniaturas") or dependencias.documento_miniaturas is None:
            return {"error": None}
        try:
            miniaturas = dependencias.documento_miniaturas(
                state["ruta_pptx"],
                str(Path(state["ruta_pptx"]).parent / "miniaturas"),
                runner=dependencias.sandbox_runner,
            )
            return {"miniaturas": [str(ruta) for ruta in miniaturas], "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "preparar_revision")}

    def interrupt_publicacion(state: GraphState, config: RunnableConfig) -> dict[str, Any]:
        """Sin efectos secundarios (ADR-10). Revisa a quien decide después de reanudar."""
        payload = {
            "tipo": "aprobacion_publicacion",
            "ruta": state.get("ruta_pptx"),
            "formato": "pptx",
            "verificacion": state.get("verificacion"),
            "miniaturas": state.get("miniaturas", []),
            "requiere_rol": "analista",
        }
        decision = interrupt(payload)
        if not isinstance(decision, dict) or not isinstance(decision.get("aprobado"), bool):
            return {
                "error": _error(
                    "E-AUT-002",
                    "la respuesta de publicación no tiene formato válido",
                    "interrupt_publicacion",
                )
            }
        try:
            contexto = obtener_run_contexto(config)
            dueno = propietario(config)
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "interrupt_publicacion")}
        if "analista" not in contexto["roles"]:
            return {
                "error": _error(
                    "E-AUT-001",
                    "la publicación requiere el rol analista",
                    "interrupt_publicacion",
                )
            }
        if decision.get("analista_id") != contexto["user_id"] or contexto["user_id"] != dueno:
            return {
                "error": _error(
                    "E-AUT-003",
                    "solo quien generó el archivo aprueba su publicación",
                    "interrupt_publicacion",
                )
            }
        return {
            "aprobado": decision["aprobado"],
            "auditoria_publicacion": {
                "analista_id": decision.get("analista_id"),
                "decision": decision.get("decision")
                or ("aprobar" if decision["aprobado"] else "rechazar"),
                "comentarios": decision.get("comentarios"),
                "timestamp": decision.get("timestamp"),
                "aprobado": decision["aprobado"],
            },
            "error": None,
        }

    def registrar_decision_publicacion(state: GraphState, config: RunnableConfig) -> dict[str, Any]:
        if dependencias.registrar_decision is None:
            return {"error": None}
        auditoria = state.get("auditoria_publicacion") or {}
        hilo = (config.get("configurable") or {}).get("thread_id", "sin-hilo")
        try:
            dependencias.registrar_decision(
                {
                    "id": f"{hilo}:publicacion",
                    "run_id": hilo,
                    "tipo": "aprobacion_publicacion",
                    "decision": auditoria.get("decision"),
                    "actor": auditoria.get("analista_id"),
                    "agente": "presentaciones",
                    "actuando_por": CUENTA_AGENTE,
                    "propietario": propietario(config),
                    "archivo": Path(str(state.get("ruta_pptx") or "")).name,
                    "discrepancias": (state.get("verificacion") or {}).get("discrepancias"),
                    "comentarios": auditoria.get("comentarios"),
                    "timestamp": auditoria.get("timestamp"),
                }
            )
            return {"error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "registrar_decision_publicacion")}

    def ruta_publicacion(state: GraphState) -> str:
        if state.get("error"):
            return "error"
        return "publicar" if state.get("aprobado") else "fin"

    def publicar(state: GraphState) -> dict[str, Any]:
        try:
            destino = state.get("ruta_salida")
            if not destino:
                raise ValueError("falta ruta_salida para publicar")
            publicar_fn = dependencias.publicar or _default_publicar
            salida = publicar_fn(state["ruta_pptx"], destino)
            return {"ruta_salida": str(salida), "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "publicar")}

    def convertir_pdf(state: GraphState) -> dict[str, Any]:
        try:
            ruta_pdf = state.get("ruta_pdf") or str(Path(state["ruta_salida"]).with_suffix(".pdf"))
            dependencias.documento_convertir(
                state["ruta_salida"],
                ruta_pdf,
                runner=dependencias.sandbox_runner,
            )
            return {"ruta_pdf": ruta_pdf, "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"error": _capturar_error(exc, "convertir_pdf")}

    def error_node(state: GraphState) -> dict[str, Any]:
        return {"error": state.get("error") or _error("E-GRA-001", "flujo rechazado", "grafo")}

    builder = StateGraph(GraphState)
    builder.add_node("validar_skill", validar_skill)
    for nombre in (
        "validar_paquete",
        "proponer_skill",
        "probar_skill",
        "preparar_aprobacion_skill",
        "interrupt_skill",
        "registrar_decision_skill",
        "promover_skill",
    ):
        builder.add_node(nombre, nodos_skill[nombre])
    builder.add_node("calcular_metricas", calcular_metricas)
    builder.add_node("planificar_graficas", lambda state: {})
    builder.add_node("generar_grafica", generar_grafica)
    builder.add_node("preparar_secciones", preparar_secciones)
    builder.add_node("planificar_redaccion", lambda state: {})
    builder.add_node("redactar_seccion", redactar_worker)
    builder.add_node("ensamblar_pptx", ensamblar_pptx)
    builder.add_node("verificar_cifras", verificar_cifras)
    builder.add_node("preparar_reintento", preparar_reintento)
    builder.add_node("preparar_revision", preparar_revision)
    builder.add_node("interrupt_publicacion", interrupt_publicacion)
    builder.add_node("registrar_decision_publicacion", registrar_decision_publicacion)
    builder.add_node("publicar", publicar)
    builder.add_node("convertir_pdf", convertir_pdf)
    builder.add_node("error", error_node)

    builder.add_edge(START, "validar_skill")
    builder.add_conditional_edges(
        "validar_skill",
        ruta_despues_validar,
        {
            "probar_skill": "probar_skill",
            "validar_paquete": "validar_paquete",
            "error": "error",
        },
    )

    def compuerta(origen: str, destino: str) -> None:
        builder.add_conditional_edges(
            origen,
            _seguir_si_no_hay_error(destino),
            {destino: destino, "error": "error"},
        )

    builder.add_conditional_edges(
        "validar_paquete",
        nodos_skill["ruta_despues_paquete"],
        {
            "proponer_skill": "proponer_skill",
            "calcular_metricas": "calcular_metricas",
            "error": "error",
        },
    )
    compuerta("proponer_skill", "probar_skill")
    compuerta("probar_skill", "preparar_aprobacion_skill")
    compuerta("preparar_aprobacion_skill", "interrupt_skill")
    compuerta("interrupt_skill", "registrar_decision_skill")
    builder.add_conditional_edges(
        "registrar_decision_skill",
        nodos_skill["ruta_despues_decision"],
        {"promover_skill": "promover_skill", "error": "error", "fin": END},
    )
    compuerta("promover_skill", "calcular_metricas")
    compuerta("calcular_metricas", "planificar_graficas")
    builder.add_conditional_edges("planificar_graficas", _route_graficas)
    builder.add_node("revisar_graficas", lambda state: {})
    builder.add_node("revisar_redaccion", lambda state: {})
    builder.add_edge("generar_grafica", "revisar_graficas")
    compuerta("revisar_graficas", "preparar_secciones")
    compuerta("preparar_secciones", "planificar_redaccion")
    builder.add_conditional_edges("planificar_redaccion", _route_redaccion)
    builder.add_edge("redactar_seccion", "revisar_redaccion")
    compuerta("revisar_redaccion", "ensamblar_pptx")
    compuerta("ensamblar_pptx", "verificar_cifras")
    builder.add_conditional_edges(
        "verificar_cifras",
        _route_after_verificacion,
        {
            "preparar_revision": "preparar_revision",
            "preparar_reintento": "preparar_reintento",
            "error": "error",
        },
    )
    builder.add_edge("preparar_reintento", "planificar_redaccion")
    compuerta("preparar_revision", "interrupt_publicacion")
    compuerta("interrupt_publicacion", "registrar_decision_publicacion")
    builder.add_conditional_edges(
        "registrar_decision_publicacion",
        ruta_publicacion,
        {"publicar": "publicar", "error": "error", "fin": END},
    )
    compuerta("publicar", "convertir_pdf")
    builder.add_edge("convertir_pdf", END)
    builder.add_edge("error", END)
    return builder.compile(checkpointer=checkpointer)


# Nombres de conveniencia para consumidores existentes y pruebas.
build_graph = construir_grafo
crear_grafo = construir_grafo

__all__ = [
    "GraphState",
    "PresentacionesDependencies",
    "RunContext",
    "build_graph",
    "construir_grafo",
    "crear_grafo",
    "obtener_run_contexto",
]
