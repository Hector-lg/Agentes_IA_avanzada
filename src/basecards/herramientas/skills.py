"""Carga y validación de skills del catálogo ``skills/``.

Una skill cumple el estándar Agent Skills (``SKILL.md`` con encabezado YAML) y el
contrato del PRD (``schema.json``, ``metrics.yaml``, ``charts.yaml``,
``metadata.json`` y, opcionalmente, ``template.pptx``).

El módulo trabaja contra el sistema de archivos; la raíz se configura con
``BASECARDS_SKILLS_DIR``. No usa red, ``eval`` ni dependencias adicionales: el
encabezado YAML se interpreta con ``yaml.safe_load``.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

import jsonschema
import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

# ---------------------------------------------------------------------------
# Constantes del contrato
# ---------------------------------------------------------------------------

ARCHIVOS_OBLIGATORIOS = ("SKILL.md", "schema.json", "metrics.yaml", "charts.yaml", "metadata.json")
ARCHIVOS_INTEGRIDAD = ("SKILL.md", "schema.json", "metrics.yaml", "charts.yaml")
ARCHIVOS_TEXTO = (*ARCHIVOS_INTEGRIDAD, "metadata.json")
ARCHIVOS_BINARIOS = (".pptx", ".docx", ".xlsx", ".pdf", ".png", ".jpg", ".jpeg", ".svg")

NOMBRE_SKILL_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
NOMBRE_USUARIO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

MARCADOR_RE = re.compile(
    r"\{\{\s*m\.(?P<metrica>[^.|}]+)\.(?P<cohorte>[^.|}]+)\."
    r"(?P<mob>[^.|}]+)\|(?P<formato>[^}]+)\}\}"
)
MARCADOR_PREFIJO = "{{m."
COHORTE_RE = re.compile(r"^(?:\d{6}|todas)$")
MOB_RE = re.compile(r"^MOB(?:0|[1-9]\d*)$")
MOB_MAX_POR_DEFECTO = 32

TOKEN_EXPRESION = re.compile(
    r"(?P<numero>\d+(?:\.\d+)?)"
    r"|(?P<identificador>[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<operador>[-+*/(),])"
    r"|(?P<espacio>\s+)"
)
FUNCIONES_DSL = {"sum", "count"}
FORMATOS_VALOR = {"pct1", "pct2", "mxn", "mxn_millones", "int"}
CUANTILES = {"q05", "q50", "q95"}

SALIDAS_VALIDAS = {
    "pptx",
    "pdf",
    "docx",
    "xlsx",
    "odt",
    "ods",
    "odp",
    "md",
    "html",
    "csv",
    "parquet",
    "json",
    "png",
    "svg",
}

HERRAMIENTAS_VALIDAS = {
    "cubo_describir_corte",
    "cubo_consultar",
    "cubo_metricas_cohorte",
    "cubo_curva_vintage",
    "cubo_diff_cortes",
    "modelo_curva_esperada",
    "modelo_comparar_estrategias",
    "incidentes_buscar_similares",
    "docs_buscar",
    "reglas_explicar",
    "skills_listar",
    "skills_leer",
    "ticket_crear",
    "ticket_comentar",
    "ticket_actualizar_campos",
    "notificar",
    "corte_dictaminar",
    "paquete_validar",
    "metricas_calcular",
    "graficas_generar",
    "pptx_ensamblar",
    "docx_ensamblar",
    "xlsx_ensamblar",
    "datos_exportar",
    "texto_renderizar",
    "documento_verificar_cifras",
    "documento_convertir",
    "documento_miniaturas",
    "skill_proponer_borrador",
    "run_python",
    "draft_risk_memo",
    "recommend_action",
}

TIPOS_GRAFICA = {"barras", "columnas", "lineas", "abanico", "mapa_calor", "tabla"}
GRAFICAS_NATIVAS = {"barras", "columnas", "lineas", "tabla"}
GRAFICAS_IMAGEN = {"abanico", "mapa_calor"}

MAX_BYTES_TEXTO = 1_000_000

# Meta-esquema de ``schema.json``. No se resuelven ``$ref`` remotos: la
# validación es local y sin red.
META_ESQUEMA_PAQUETE: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "required": ["version", "diccionario", "llave", "columnas"],
    "additionalProperties": False,
    "properties": {
        "$schema": {"type": "string"},
        "version": {"type": "integer", "minimum": 1},
        "diccionario": {"type": "string", "minLength": 1},
        "granularidad": {"type": "string"},
        "llave": {
            "type": "array",
            "minItems": 1,
            "uniqueItems": True,
            "items": {"type": "string", "minLength": 1},
        },
        "columnas": {
            "type": "object",
            "minProperties": 1,
            "additionalProperties": {"$ref": "#/$defs/columna"},
        },
        "catalogos": {
            "type": "object",
            "additionalProperties": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "string"},
            },
        },
        "reglas": {"type": "array", "items": {"$ref": "#/$defs/regla"}},
    },
    "$defs": {
        "columna": {
            "type": "object",
            "required": ["tipo", "rol"],
            "additionalProperties": False,
            "properties": {
                "tipo": {"enum": ["entero", "real", "catalogo"]},
                "rol": {"enum": ["dimension", "metrica"]},
                "min": {"type": "number"},
                "max": {"type": "number"},
                "catalogo": {"type": "string", "minLength": 1},
                "descripcion": {"type": "string"},
            },
        },
        "regla": {
            "type": "object",
            "required": ["id", "expresion"],
            "additionalProperties": False,
            "properties": {
                "id": {"type": "string", "pattern": "^[A-Z]-\\d{2}$"},
                "severidad": {"enum": ["critica", "alta", "media", "baja"]},
                "expresion": {"type": "string", "minLength": 1},
                "condicion": {"type": "string"},
                "tolerancia": {"type": "number"},
                "descripcion": {"type": "string"},
            },
        },
    },
}


# ---------------------------------------------------------------------------
# Errores y modelos
# ---------------------------------------------------------------------------


class SkillError(Exception):
    """Error de carga o validación con código estable."""

    def __init__(self, codigo: str, mensaje: str, archivo: str = "", ruta: str = "") -> None:
        super().__init__(f"{codigo}: {mensaje}")
        self.codigo = codigo
        self.mensaje = mensaje
        self.archivo = archivo
        self.ruta = ruta


class Hallazgo(BaseModel):
    codigo: str
    mensaje: str
    archivo: str = ""
    ruta: str = ""
    severidad: Literal["error", "advertencia"] = "error"


class ResultadoValidacion(BaseModel):
    skill: str
    version: str | None = None
    valido: bool
    errores: list[Hallazgo] = Field(default_factory=list)
    advertencias: list[Hallazgo] = Field(default_factory=list)
    archivos_presentes: list[str] = Field(default_factory=list)

    def resumen(self) -> str:
        estado = "OK" if self.valido else "CON ERRORES"
        lineas = [f"{self.skill} {self.version or ''}".strip() + f": {estado}"]
        lineas.append(f"  errores: {len(self.errores)} | advertencias: {len(self.advertencias)}")
        for hallazgo in [*self.errores, *self.advertencias]:
            ubicacion = f" ({hallazgo.ruta})" if hallazgo.ruta else ""
            lineas.append(
                f"  [{hallazgo.codigo}] {hallazgo.archivo}: {hallazgo.mensaje}{ubicacion}"
            )
        return "\n".join(lineas)


class ResumenSkill(BaseModel):
    nombre: str
    version: str | None = None
    descripcion: str = ""
    aprobador: str | None = None
    fecha_aprobacion: date | None = None
    salidas: list[str] = Field(default_factory=list)
    ruta: str
    origen: Literal["aprobadas", "borradores"]
    valido: bool = True


class FrenteSkill(BaseModel):
    """Encabezado YAML de ``SKILL.md`` (estándar Agent Skills)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    name: str
    description: str
    allowed_tools: list[str] = Field(default_factory=list, alias="allowed-tools")
    salidas: list[str] = Field(default_factory=list)

    @field_validator("allowed_tools", mode="before")
    @classmethod
    def _separar_herramientas(cls, valor: Any) -> Any:
        # El estándar Agent Skills admite una cadena separada por espacios.
        if isinstance(valor, str):
            return valor.split()
        return valor

    @field_validator("salidas", mode="before")
    @classmethod
    def _separar_salidas(cls, valor: Any) -> Any:
        if isinstance(valor, str):
            return [parte for parte in valor.replace(",", " ").split() if parte]
        return valor


class MetadataSkill(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str
    autor: str
    aprobador: str
    fecha_aprobacion: date
    diccionario: str
    hash_template: str | None = None
    hash_contenido: str
    salidas: list[str] = Field(default_factory=list)
    cambios: str = ""

    @field_validator("version")
    @classmethod
    def _semver(cls, valor: str) -> str:
        if not VERSION_RE.fullmatch(valor):
            raise ValueError("usa SemVer MAJOR.MINOR.PATCH, por ejemplo 1.0.0")
        return valor

    @field_validator("hash_contenido")
    @classmethod
    def _hash_contenido(cls, valor: str) -> str:
        if not HASH_RE.fullmatch(valor):
            raise ValueError("usa sha256:<64 hex>")
        return valor

    @field_validator("hash_template")
    @classmethod
    def _hash_template(cls, valor: str | None) -> str | None:
        if valor is not None and not HASH_RE.fullmatch(valor):
            raise ValueError("usa sha256:<64 hex> o null")
        return valor


class Agregado(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sum: str | None = None
    count: str | None = None

    @model_validator(mode="after")
    def _exactamente_uno(self) -> Agregado:
        if (self.sum is None) == (self.count is None):
            raise ValueError("usa exactamente una de las claves sum o count")
        return self


class Metrica(BaseModel):
    model_config = ConfigDict(extra="forbid")

    descripcion: str = ""
    numerador: Agregado | None = None
    denominador: Agregado | None = None
    expresion: str | None = None
    formato: str

    @model_validator(mode="after")
    def _forma(self) -> Metrica:
        if self.expresion is not None:
            if self.numerador is not None or self.denominador is not None:
                raise ValueError("usa expresion o numerador/denominador, nunca ambos")
            return self
        if self.numerador is None or self.denominador is None:
            raise ValueError("faltan numerador y denominador, o una expresion")
        return self


class FiltroExposicion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    columna: str
    min: float


class IndicadorEsperado(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metrica: str
    nombre: str


class Esperadas(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fuente: str
    alias_modelo: str = "champion"
    indicadores: list[IndicadorEsperado] = Field(min_length=1)
    cuantiles: list[str] = Field(min_length=1)

    @field_validator("cuantiles")
    @classmethod
    def _cuantiles(cls, valores: list[str]) -> list[str]:
        desconocidos = set(valores) - CUANTILES
        if desconocidos:
            raise ValueError(f"cuantiles no soportados: {sorted(desconocidos)}")
        return valores


class MetricasDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    skill: str | None = None
    filtro_exposicion: FiltroExposicion | None = None
    metricas: dict[str, Metrica] = Field(min_length=1)
    # Columnas que el cubo entrega por mes y que la métrica necesita acumuladas
    # hasta el MOB reportado (p. ej. EXPENSES_TOTAL). Solo se admiten con sum().
    acumulados: list[str] = Field(default_factory=list)
    esperadas: Esperadas | None = None
    agrupaciones: list[str] = Field(default_factory=list)


class SerieGrafica(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metrica: str
    agrupacion: list[str] = Field(default_factory=list)
    etiqueta: str | None = None
    banda: str | None = None


class Grafica(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tipo: Literal["barras", "columnas", "lineas", "abanico", "mapa_calor", "tabla"]
    nativa: bool
    motor: str | None = None
    titulo: str | None = None
    eje_x: str | None = None
    series: list[SerieGrafica] = Field(default_factory=list)
    origen: str | None = None
    indicador: str | None = None
    columnas: list[str] = Field(default_factory=list)
    max_filas: int | None = None
    filtro: str | None = None
    # Corte transversal: MOB en el que se evalúa una gráfica o tabla sin eje MOB.
    mob: int | None = None
    # Métrica por la que se ordena (de mayor a menor) una tabla de métricas.
    orden: str | None = None

    @field_validator("max_filas")
    @classmethod
    def _max_filas(cls, valor: int | None) -> int | None:
        if valor is not None and not 1 <= valor <= 100:
            raise ValueError("max_filas debe estar entre 1 y 100")
        return valor


class GraficasDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    estilos: dict[str, Any] = Field(default_factory=dict)
    graficas: dict[str, Grafica] = Field(min_length=1)


class _Acumulador:
    def __init__(self) -> None:
        self.errores: list[Hallazgo] = []
        self.advertencias: list[Hallazgo] = []

    def error(self, codigo: str, mensaje: str, archivo: str = "", ruta: str = "") -> None:
        self.errores.append(Hallazgo(codigo=codigo, mensaje=mensaje, archivo=archivo, ruta=ruta))

    def advertencia(self, codigo: str, mensaje: str, archivo: str = "", ruta: str = "") -> None:
        self.advertencias.append(
            Hallazgo(
                codigo=codigo,
                mensaje=mensaje,
                archivo=archivo,
                ruta=ruta,
                severidad="advertencia",
            )
        )

    def agregar(self, exc: SkillError) -> None:
        self.error(exc.codigo, exc.mensaje, exc.archivo, exc.ruta)


# ---------------------------------------------------------------------------
# Lectura de archivos
# ---------------------------------------------------------------------------


def raiz_skills(raiz: Path | None = None) -> Path:
    """Raíz del catálogo de skills (``BASECARDS_SKILLS_DIR`` o ``<repo>/skills``)."""
    if raiz is not None:
        return Path(raiz).expanduser().resolve()
    entorno = os.environ.get("BASECARDS_SKILLS_DIR")
    if entorno:
        return Path(entorno).expanduser().resolve()
    return Path(__file__).resolve().parents[3] / "skills"


def _validar_nombre(nombre: str, *, archivo: str = "") -> None:
    if not NOMBRE_SKILL_RE.fullmatch(nombre):
        raise SkillError(
            "E-SKL-002",
            f"nombre inválido '{nombre}': usa minúsculas, números y guiones (2-64)",
            archivo,
        )


def _validar_usuario(user_id: str) -> None:
    if not NOMBRE_USUARIO_RE.fullmatch(user_id):
        raise SkillError("E-SKL-062", f"user_id inválido '{user_id}'")


def _dentro_de(ruta: Path, base: Path) -> bool:
    try:
        ruta.resolve().relative_to(base.resolve())
    except ValueError:
        return False
    return True


def _leer_texto(ruta: Path) -> str:
    if not ruta.is_file():
        raise SkillError("E-SKL-001", f"falta el archivo {ruta.name}", ruta.name)
    if ruta.stat().st_size > MAX_BYTES_TEXTO:
        raise SkillError("E-SKL-061", f"{ruta.name} supera {MAX_BYTES_TEXTO} bytes", ruta.name)
    try:
        return ruta.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise SkillError("E-SKL-061", f"{ruta.name} no es UTF-8 válido", ruta.name) from exc


def _formatear_validacion(exc: ValidationError) -> str:
    partes = []
    for error in exc.errors()[:5]:
        ubicacion = ".".join(str(p) for p in error["loc"])
        partes.append(f"{ubicacion}: {error['msg']}")
    return "; ".join(partes)


def _partir_skill_md(texto: str) -> tuple[dict[str, Any], str]:
    lineas = texto.lstrip("\ufeff").splitlines()
    if not lineas or lineas[0].strip() != "---":
        raise SkillError("E-SKL-003", "SKILL.md debe iniciar con --- en la primera línea")
    cierre = next((i for i in range(1, len(lineas)) if lineas[i].strip() == "---"), None)
    if cierre is None:
        raise SkillError("E-SKL-003", "falta el cierre --- del encabezado YAML")
    try:
        datos = yaml.safe_load("\n".join(lineas[1:cierre])) or {}
    except yaml.YAMLError as exc:
        raise SkillError("E-SKL-003", f"encabezado YAML inválido: {exc}") from exc
    if not isinstance(datos, dict):
        raise SkillError("E-SKL-003", "el encabezado YAML debe ser un mapa")
    return datos, "\n".join(lineas[cierre + 1 :])


def _cargar_metadata(ruta: Path) -> MetadataSkill:
    try:
        datos = json.loads(_leer_texto(ruta / "metadata.json"))
    except json.JSONDecodeError as exc:
        raise SkillError("E-SKL-050", f"JSON inválido: {exc}", "metadata.json") from exc
    try:
        return MetadataSkill.model_validate(datos)
    except ValidationError as exc:
        raise SkillError("E-SKL-050", _formatear_validacion(exc), "metadata.json") from exc


def _cargar_yaml(ruta: Path, modelo: type[BaseModel], codigo: str) -> Any:
    try:
        datos = yaml.safe_load(_leer_texto(ruta)) or {}
    except yaml.YAMLError as exc:
        raise SkillError(codigo, f"YAML inválido: {exc}", ruta.name) from exc
    if not isinstance(datos, dict):
        raise SkillError(codigo, "el archivo debe ser un mapa YAML", ruta.name)
    try:
        return modelo.model_validate(datos)
    except ValidationError as exc:
        raise SkillError(codigo, _formatear_validacion(exc), ruta.name) from exc


def skill_hash_contenido(ruta: Path) -> str:
    """sha256 estable sobre los archivos de texto de la skill.

    Los finales de línea se normalizan: git los cambia según el sistema y el mismo
    contenido debe dar el mismo hash en Windows y en Linux.
    """
    digest = hashlib.sha256()
    for nombre in ARCHIVOS_INTEGRIDAD:
        archivo = Path(ruta) / nombre
        if not archivo.is_file():
            continue
        digest.update(nombre.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(archivo.read_bytes().replace(b"\r\n", b"\n"))
        digest.update(b"\x00")
    return f"sha256:{digest.hexdigest()}"


def _hash_archivo(ruta: Path) -> str:
    return f"sha256:{hashlib.sha256(ruta.read_bytes()).hexdigest()}"


# ---------------------------------------------------------------------------
# Validación semántica
# ---------------------------------------------------------------------------


def _validar_frente(frente: FrenteSkill, nombre: str, acc: _Acumulador) -> None:
    if frente.name != nombre:
        acc.error(
            "E-SKL-002",
            f"el encabezado declara '{frente.name}' y la carpeta se llama '{nombre}'",
            "SKILL.md",
            "name",
        )
    if not frente.description.strip():
        acc.error("E-SKL-003", "falta description en el encabezado", "SKILL.md", "description")
    if len(frente.description) > 1024:
        acc.error("E-SKL-003", "description supera 1024 caracteres", "SKILL.md", "description")
    if not frente.allowed_tools:
        acc.error("E-SKL-004", "falta allowed-tools", "SKILL.md", "allowed-tools")
    for herramienta in frente.allowed_tools:
        if herramienta not in HERRAMIENTAS_VALIDAS:
            acc.error(
                "E-SKL-004",
                f"herramienta desconocida '{herramienta}'",
                "SKILL.md",
                "allowed-tools",
            )
    if not frente.salidas:
        acc.error("E-SKL-005", "falta salidas en el encabezado", "SKILL.md", "salidas")
    for salida in frente.salidas:
        if salida not in SALIDAS_VALIDAS:
            acc.error("E-SKL-005", f"salida no permitida '{salida}'", "SKILL.md", "salidas")


def _identificadores(texto: str) -> list[str]:
    return re.findall(r"[A-Za-z_][A-Za-z0-9_]*", texto)


def _validar_esquema_paquete(datos: Any, acc: _Acumulador) -> dict[str, Any] | None:
    if not isinstance(datos, dict):
        acc.error("E-SKL-010", "schema.json debe ser un objeto JSON", "schema.json")
        return None
    try:
        jsonschema.Draft202012Validator(META_ESQUEMA_PAQUETE).validate(datos)
    except jsonschema.ValidationError as exc:
        ruta = "/".join(str(p) for p in exc.absolute_path)
        acc.error("E-SKL-010", exc.message, "schema.json", ruta)
        return None

    columnas: dict[str, Any] = datos["columnas"]
    catalogos: dict[str, Any] = datos.get("catalogos", {})

    for nombre, columna in columnas.items():
        if columna.get("catalogo") and columna["catalogo"] not in catalogos:
            acc.error(
                "E-SKL-012",
                f"catálogo '{columna['catalogo']}' no definido en catalogos",
                "schema.json",
                f"columnas.{nombre}.catalogo",
            )
        if "min" in columna and "max" in columna and columna["min"] > columna["max"]:
            acc.error(
                "E-SKL-011",
                f"min mayor que max en la columna {nombre}",
                "schema.json",
                f"columnas.{nombre}",
            )

    for clave in datos["llave"]:
        if clave not in columnas:
            acc.error(
                "E-SKL-011",
                f"la llave '{clave}' no existe en columnas",
                "schema.json",
                "llave",
            )
        elif columnas[clave]["rol"] != "dimension":
            acc.error(
                "E-SKL-011",
                f"la llave '{clave}' no es una dimensión",
                "schema.json",
                "llave",
            )

    for indice, regla in enumerate(datos.get("reglas", [])):
        texto = f"{regla.get('expresion', '')} {regla.get('condicion', '')}"
        for identificador in _identificadores(texto):
            if identificador not in columnas and identificador not in {"true", "false"}:
                acc.error(
                    "E-SKL-013",
                    f"la regla {regla['id']} usa la columna inexistente '{identificador}'",
                    "schema.json",
                    f"reglas[{indice}]",
                )
    return datos


def _validar_expresion(
    expresion: str,
    columnas: dict[str, Any],
    acc: _Acumulador,
    ruta: str,
) -> None:
    tokens: list[tuple[str, str]] = []
    posicion = 0
    while posicion < len(expresion):
        coincidencia = TOKEN_EXPRESION.match(expresion, posicion)
        if coincidencia is None:
            acc.error(
                "E-SKL-022",
                f"carácter no permitido en la expresión: {expresion[posicion]!r}",
                "metrics.yaml",
                ruta,
            )
            return
        posicion = coincidencia.end()
        if coincidencia.lastgroup != "espacio":
            tokens.append((coincidencia.lastgroup or "", coincidencia.group()))
    if not tokens:
        acc.error("E-SKL-022", "expresión vacía", "metrics.yaml", ruta)
        return

    nivel = 0
    for posicion, (tipo, valor) in enumerate(tokens):
        if tipo != "identificador":
            if valor == "(":
                nivel += 1
            elif valor == ")":
                nivel -= 1
                if nivel < 0:
                    acc.error("E-SKL-022", "paréntesis desbalanceados", "metrics.yaml", ruta)
                    return
            continue
        siguiente = tokens[posicion + 1][1] if posicion + 1 < len(tokens) else ""
        if valor in FUNCIONES_DSL:
            if siguiente != "(":
                acc.error(
                    "E-SKL-022",
                    f"la función {valor} requiere paréntesis",
                    "metrics.yaml",
                    ruta,
                )
        elif siguiente == "(":
            acc.error(
                "E-SKL-022",
                f"función no permitida '{valor}'; solo sum y count",
                "metrics.yaml",
                ruta,
            )
        elif valor not in columnas:
            acc.error(
                "E-SKL-021",
                f"columna inexistente '{valor}'",
                "metrics.yaml",
                ruta,
            )
    if nivel != 0:
        acc.error("E-SKL-022", "paréntesis desbalanceados", "metrics.yaml", ruta)


def _validar_metricas(doc: MetricasDoc, columnas: dict[str, Any], acc: _Acumulador) -> None:
    dimensiones = {n for n, c in columnas.items() if c.get("rol") == "dimension"}
    acumulados: set[str] = set()
    for columna in doc.acumulados:
        if columna in acumulados:
            acc.error(
                "E-SKL-024",
                f"columna acumulada duplicada '{columna}'",
                "metrics.yaml",
                "acumulados",
            )
            continue
        acumulados.add(columna)
        if columna not in columnas:
            acc.error(
                "E-SKL-024",
                f"columna acumulada inexistente '{columna}'",
                "metrics.yaml",
                "acumulados",
            )
        elif columnas[columna].get("rol") != "metrica":
            acc.error(
                "E-SKL-024",
                f"la columna acumulada '{columna}' no es una métrica del schema",
                "metrics.yaml",
                "acumulados",
            )

    for nombre, metrica in doc.metricas.items():
        ruta = f"metricas.{nombre}"
        if metrica.formato not in FORMATOS_VALOR:
            acc.error(
                "E-SKL-023",
                f"formato desconocido '{metrica.formato}'",
                "metrics.yaml",
                f"{ruta}.formato",
            )
        if metrica.expresion is not None:
            _validar_expresion(metrica.expresion, columnas, acc, f"{ruta}.expresion")
            for columna in acumulados:
                if re.search(
                    rf"count\s*\(\s*{re.escape(columna)}\s*\)",
                    metrica.expresion,
                    re.IGNORECASE,
                ):
                    acc.error(
                        "E-SKL-024",
                        f"la columna acumulada '{columna}' solo admite sum()",
                        "metrics.yaml",
                        f"{ruta}.expresion",
                    )
        for campo in ("numerador", "denominador"):
            agregado = getattr(metrica, campo)
            if agregado is None:
                continue
            columna = agregado.sum or agregado.count or ""
            if columna not in columnas:
                acc.error(
                    "E-SKL-021",
                    f"columna inexistente '{columna}'",
                    "metrics.yaml",
                    f"{ruta}.{campo}",
                )
            if agregado.count is not None and agregado.count in acumulados:
                acc.error(
                    "E-SKL-024",
                    f"la columna acumulada '{agregado.count}' solo admite sum()",
                    "metrics.yaml",
                    f"{ruta}.{campo}",
                )

    filtro = doc.filtro_exposicion
    if filtro is not None and filtro.columna not in columnas:
        acc.error(
            "E-SKL-021",
            f"columna inexistente '{filtro.columna}'",
            "metrics.yaml",
            "filtro_exposicion.columna",
        )

    for agrupacion in doc.agrupaciones:
        if agrupacion not in dimensiones:
            acc.error(
                "E-SKL-021",
                f"agrupación '{agrupacion}' no es una dimensión del schema",
                "metrics.yaml",
                "agrupaciones",
            )

    if doc.esperadas is not None:
        for indicador in doc.esperadas.indicadores:
            if indicador.metrica not in doc.metricas:
                acc.error(
                    "E-SKL-021",
                    f"el indicador esperado usa la métrica inexistente '{indicador.metrica}'",
                    "metrics.yaml",
                    "esperadas.indicadores",
                )


def _nombres_metricas(doc: MetricasDoc) -> set[str]:
    nombres = set(doc.metricas)
    if doc.esperadas is not None:
        for indicador in doc.esperadas.indicadores:
            for cuantil in doc.esperadas.cuantiles:
                nombres.add(f"{cuantil}_{indicador.nombre}")
    return nombres


def _validar_graficas(
    doc: GraficasDoc,
    doc_metricas: MetricasDoc | None,
    columnas: dict[str, Any],
    cuerpo: str,
    acc: _Acumulador,
) -> None:
    dimensiones = {n for n, c in columnas.items() if c.get("rol") == "dimension"}
    metricas = _nombres_metricas(doc_metricas) if doc_metricas else set()

    for grafica_id, grafica in doc.graficas.items():
        ruta = f"graficas.{grafica_id}"
        if grafica.tipo in GRAFICAS_NATIVAS and not grafica.nativa:
            acc.error(
                "E-SKL-032",
                f"la gráfica '{grafica.tipo}' debe ser nativa de PowerPoint",
                "charts.yaml",
                ruta,
            )
        if grafica.tipo in GRAFICAS_IMAGEN:
            if grafica.nativa:
                acc.error(
                    "E-SKL-032",
                    f"la gráfica '{grafica.tipo}' se genera como imagen matplotlib",
                    "charts.yaml",
                    ruta,
                )
            if grafica.motor != "matplotlib":
                acc.error(
                    "E-SKL-032",
                    "las gráficas de imagen requieren motor: matplotlib",
                    "charts.yaml",
                    ruta,
                )
        if grafica.eje_x is not None and grafica.eje_x not in dimensiones:
            acc.error(
                "E-SKL-032",
                f"eje_x '{grafica.eje_x}' no es una dimensión del schema",
                "charts.yaml",
                f"{ruta}.eje_x",
            )
        if grafica.tipo != "tabla" and not grafica.series:
            acc.error("E-SKL-030", "la gráfica no declara series", "charts.yaml", ruta)
        if grafica.tipo == "tabla" and not grafica.columnas:
            acc.error("E-SKL-030", "la tabla no declara columnas", "charts.yaml", ruta)
        if grafica.indicador is not None:
            indicadores = (
                {indicador.metrica for indicador in doc_metricas.esperadas.indicadores}
                if doc_metricas is not None and doc_metricas.esperadas is not None
                else set()
            )
            if grafica.indicador not in indicadores:
                acc.error(
                    "E-SKL-033",
                    f"indicador desconocido '{grafica.indicador}'",
                    "charts.yaml",
                    f"{ruta}.indicador",
                )
        mob_max = columnas.get("MOB", {}).get("max")
        if grafica.mob is not None and (
            grafica.mob < 0 or (mob_max is not None and grafica.mob > mob_max)
        ):
            acc.error("E-SKL-034", f"mob fuera de rango {grafica.mob}", "charts.yaml", ruta)
        if grafica.tipo == "tabla" and grafica.origen == "metricas":
            for columna in grafica.columnas:
                if columna not in dimensiones and columna not in metricas:
                    acc.error(
                        "E-SKL-034",
                        f"la columna '{columna}' no es dimensión ni métrica",
                        "charts.yaml",
                        f"{ruta}.columnas",
                    )
        if grafica.orden is not None and grafica.orden not in grafica.columnas:
            acc.error(
                "E-SKL-034",
                f"orden '{grafica.orden}' no es una columna de la tabla",
                "charts.yaml",
                f"{ruta}.orden",
            )
        for serie in grafica.series:
            if doc_metricas is not None and serie.metrica not in metricas:
                acc.error(
                    "E-SKL-031",
                    f"métrica inexistente '{serie.metrica}'",
                    "charts.yaml",
                    f"{ruta}.series",
                )
            for agrupacion in serie.agrupacion:
                if agrupacion not in dimensiones:
                    acc.error(
                        "E-SKL-021",
                        f"agrupación '{agrupacion}' no es una dimensión del schema",
                        "charts.yaml",
                        f"{ruta}.series",
                    )
        if grafica_id not in cuerpo:
            acc.advertencia(
                "W-SKL-103",
                f"la gráfica '{grafica_id}' no se menciona en SKILL.md",
                "charts.yaml",
                ruta,
            )


def _es_plantilla(valor: str) -> bool:
    limpio = valor.strip()
    return limpio.startswith("<") or limpio == "*"


def _validar_marcadores(cuerpo: str, nombres: set[str], mob_max: int, acc: _Acumulador) -> None:
    encontrados = list(MARCADOR_RE.finditer(cuerpo))
    if cuerpo.count(MARCADOR_PREFIJO) != len(encontrados):
        acc.error(
            "E-SKL-040",
            "hay marcadores m.* con formato inválido; usa {{m.metrica.cohorte.MOBn|formato}}",
            "SKILL.md",
        )
    for marcador in encontrados:
        metrica = marcador.group("metrica").strip()
        cohorte = marcador.group("cohorte").strip()
        mob = marcador.group("mob").strip()
        formato = marcador.group("formato").strip()
        if any(_es_plantilla(v) for v in (metrica, cohorte, mob, formato)):
            continue
        if metrica not in nombres:
            acc.error(
                "E-SKL-040",
                f"el marcador usa la métrica inexistente '{metrica}'",
                "SKILL.md",
            )
        if not COHORTE_RE.fullmatch(cohorte):
            acc.error(
                "E-SKL-040",
                f"cohorte inválida '{cohorte}'; usa AAAAMM o 'todas'",
                "SKILL.md",
            )
        if not MOB_RE.fullmatch(mob):
            acc.error(
                "E-SKL-040",
                f"MOB inválido '{mob}'; usa MOB0 a MOB{mob_max}",
                "SKILL.md",
            )
        elif int(mob.removeprefix("MOB")) > mob_max:
            acc.error(
                "E-SKL-040",
                f"MOB fuera de rango '{mob}'; usa MOB0 a MOB{mob_max}",
                "SKILL.md",
            )
        if formato not in FORMATOS_VALOR:
            acc.error(
                "E-SKL-040",
                f"formato desconocido '{formato}'",
                "SKILL.md",
            )


def _validar_integridad(
    ruta: Path,
    metadata: MetadataSkill,
    frente: FrenteSkill | None,
    esquema: dict[str, Any] | None,
    cuerpo: str,
    nombres_metricas: set[str],
    acc: _Acumulador,
) -> None:
    if esquema is not None and metadata.diccionario != esquema.get("diccionario"):
        acc.error(
            "E-SKL-052",
            "metadata.diccionario no coincide con schema.json",
            "metadata.json",
            "diccionario",
        )
    if frente is not None and set(metadata.salidas) != set(frente.salidas):
        acc.advertencia(
            "W-SKL-104",
            "metadata.salidas no coincide con el encabezado de SKILL.md",
            "metadata.json",
            "salidas",
        )

    calculado = skill_hash_contenido(ruta)
    if calculado != metadata.hash_contenido:
        acc.error(
            "E-SKL-051",
            f"hash_contenido no coincide; recalcula con skill_hash_contenido() ({calculado})",
            "metadata.json",
            "hash_contenido",
        )

    plantilla = ruta / "template.pptx"
    if plantilla.is_file():
        if metadata.hash_template is None:
            acc.advertencia(
                "W-SKL-105",
                "template.pptx presente pero hash_template es null",
                "metadata.json",
                "hash_template",
            )
        elif _hash_archivo(plantilla) != metadata.hash_template:
            acc.error(
                "E-SKL-051",
                "hash_template no coincide con template.pptx",
                "metadata.json",
                "hash_template",
            )
    elif metadata.hash_template is not None:
        acc.error(
            "E-SKL-051",
            "hash_template declarado pero falta template.pptx",
            "metadata.json",
            "hash_template",
        )

    mob_max = MOB_MAX_POR_DEFECTO
    if esquema is not None:
        maximo = esquema.get("columnas", {}).get("MOB", {}).get("max")
        if isinstance(maximo, (int, float)):
            mob_max = int(maximo)
    _validar_marcadores(cuerpo, nombres_metricas, mob_max, acc)


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------


#: Formatos que el agente de presentaciones sabe ensamblar como archivo principal.
FORMATOS_DOCUMENTO = ("pptx", "docx")


def skill_formato_principal(ruta: Path | str) -> str:
    """``pptx`` o ``docx``: el primer formato de ``salidas`` que el agente sabe ensamblar.

    Una skill sin ninguno de los dos (o ilegible) se trata como presentación, el caso de
    siempre.
    """
    try:
        datos, _ = _partir_skill_md(_leer_texto(Path(ruta) / "SKILL.md"))
        salidas = FrenteSkill.model_validate(datos).salidas
    except (SkillError, ValidationError):
        return "pptx"
    return next((s for s in salidas if s in FORMATOS_DOCUMENTO), "pptx")


def skill_validar(ruta: Path, *, raiz: Path | None = None) -> ResultadoValidacion:
    """Valida una skill completa y devuelve errores y advertencias."""
    ruta = Path(ruta).expanduser().resolve()
    acc = _Acumulador()
    nombre, version_carpeta = _nombre_logico(ruta)

    if raiz is not None and not _dentro_de(ruta, Path(raiz)):
        return ResultadoValidacion(
            skill=nombre,
            valido=False,
            errores=[
                Hallazgo(
                    codigo="E-SKL-060",
                    mensaje=f"la ruta {ruta} queda fuera de {raiz}",
                )
            ],
        )

    if not ruta.is_dir():
        return ResultadoValidacion(
            skill=nombre,
            valido=False,
            errores=[Hallazgo(codigo="E-SKL-060", mensaje=f"la skill no existe: {ruta}")],
        )

    if not NOMBRE_SKILL_RE.fullmatch(nombre):
        acc.error(
            "E-SKL-002",
            f"nombre de carpeta inválido '{nombre}'",
        )

    presentes = sorted(p.name for p in ruta.iterdir() if p.is_file())
    for requerido in ARCHIVOS_OBLIGATORIOS:
        if not (ruta / requerido).is_file():
            acc.error("E-SKL-001", f"falta el archivo obligatorio {requerido}", requerido)
    # La plantilla solo importa si el archivo principal es una presentación; un reporte Word
    # no la usa (la derivación de skills la quita a propósito).
    if not (ruta / "template.pptx").is_file() and skill_formato_principal(ruta) == "pptx":
        acc.advertencia(
            "W-SKL-100",
            "sin template.pptx: se usa config/branding/template_banamex.pptx",
            "template.pptx",
        )
    for carpeta in ("ejemplos", "tests"):
        if not (ruta / carpeta).is_dir():
            acc.advertencia("W-SKL-101", f"falta la carpeta {carpeta}/", carpeta)

    metadata: MetadataSkill | None = None
    version: str | None = None
    if (ruta / "metadata.json").is_file():
        try:
            metadata = _cargar_metadata(ruta)
            version = metadata.version
            if version_carpeta is not None and version_carpeta != metadata.version:
                acc.error(
                    "E-SKL-053",
                    f"la carpeta dice {version_carpeta} y metadata.version {metadata.version}",
                    "metadata.json",
                    "version",
                )
            if metadata.name != nombre:
                acc.error(
                    "E-SKL-002",
                    f"metadata.name '{metadata.name}' no coincide con la carpeta '{nombre}'",
                    "metadata.json",
                    "name",
                )
        except SkillError as exc:
            acc.agregar(exc)

    frente: FrenteSkill | None = None
    cuerpo = ""
    if (ruta / "SKILL.md").is_file():
        try:
            datos, cuerpo = _partir_skill_md(_leer_texto(ruta / "SKILL.md"))
            frente = FrenteSkill.model_validate(datos)
            _validar_frente(frente, nombre, acc)
        except SkillError as exc:
            acc.agregar(exc)
        except ValidationError as exc:
            acc.error("E-SKL-003", _formatear_validacion(exc), "SKILL.md")

    esquema_datos: dict[str, Any] | None = None
    if (ruta / "schema.json").is_file():
        try:
            crudo = json.loads(_leer_texto(ruta / "schema.json"))
        except json.JSONDecodeError as exc:
            acc.error("E-SKL-010", f"JSON inválido: {exc}", "schema.json")
        else:
            esquema_datos = _validar_esquema_paquete(crudo, acc)

    columnas = (esquema_datos or {}).get("columnas", {})
    metricas_doc: MetricasDoc | None = None
    if (ruta / "metrics.yaml").is_file():
        try:
            metricas_doc = _cargar_yaml(ruta / "metrics.yaml", MetricasDoc, "E-SKL-020")
        except SkillError as exc:
            acc.agregar(exc)
        else:
            if columnas:
                _validar_metricas(metricas_doc, columnas, acc)
            else:
                acc.advertencia(
                    "W-SKL-102",
                    "no se pudo cruzar metrics.yaml: schema.json inválido",
                    "metrics.yaml",
                )

    graficas_doc: GraficasDoc | None = None
    if (ruta / "charts.yaml").is_file():
        try:
            graficas_doc = _cargar_yaml(ruta / "charts.yaml", GraficasDoc, "E-SKL-030")
        except SkillError as exc:
            acc.agregar(exc)
        else:
            if columnas:
                _validar_graficas(graficas_doc, metricas_doc, columnas, cuerpo, acc)
            else:
                acc.advertencia(
                    "W-SKL-102",
                    "no se pudo cruzar charts.yaml: schema.json inválido",
                    "charts.yaml",
                )

    if metadata is not None:
        nombres = _nombres_metricas(metricas_doc) if metricas_doc else set()
        _validar_integridad(ruta, metadata, frente, esquema_datos, cuerpo, nombres, acc)

    return ResultadoValidacion(
        skill=nombre,
        version=version,
        valido=not acc.errores,
        errores=acc.errores,
        advertencias=acc.advertencias,
        archivos_presentes=presentes,
    )


def _ubicar_skill(
    base: Path, skill: str, *, user_id: str | None = None
) -> tuple[Path, Literal["aprobadas", "borradores"]]:
    _validar_nombre(skill)
    candidatos: list[tuple[Path, Literal["aprobadas", "borradores"]]] = []
    aprobada = base / "aprobadas" / skill
    if aprobada.is_dir():
        candidatos.append((aprobada, "aprobadas"))
    if user_id:
        _validar_usuario(user_id)
        borrador = base / "borradores" / user_id / skill
        if borrador.is_dir():
            candidatos.append((borrador, "borradores"))
    if not candidatos:
        raise SkillError(
            "E-SKL-001",
            f"skill '{skill}' no encontrada en aprobadas ni en borradores del usuario",
        )
    ruta, origen = candidatos[0]
    ruta = ruta.resolve()
    if not _dentro_de(ruta, base):
        raise SkillError("E-SKL-060", f"la ruta {ruta} queda fuera de {base}")
    return ruta, origen


def skills_listar(
    raiz: Path | None = None,
    *,
    incluir_borradores: bool = False,
    user_id: str | None = None,
) -> list[ResumenSkill]:
    """Skills aprobadas (y borradores del propio usuario) con su versión."""
    base = raiz_skills(raiz)
    carpetas: list[tuple[Path, Literal["aprobadas", "borradores"]]] = [
        (base / "aprobadas", "aprobadas")
    ]
    if incluir_borradores:
        if not user_id:
            raise SkillError("E-SKL-062", "incluir_borradores requiere user_id")
        _validar_usuario(user_id)
        carpetas.append((base / "borradores" / user_id, "borradores"))

    resumenes: list[ResumenSkill] = []
    for carpeta, origen in carpetas:
        if not carpeta.is_dir():
            continue
        for hija in sorted(carpeta.iterdir(), key=lambda p: p.name):
            if not hija.is_dir() or hija.name.startswith((".", "_")):
                continue
            if not _dentro_de(hija, base):
                continue
            version: str | None = None
            descripcion = ""
            aprobador: str | None = None
            fecha: date | None = None
            salidas: list[str] = []
            valido = True
            try:
                metadata = _cargar_metadata(hija)
                datos, _ = _partir_skill_md(_leer_texto(hija / "SKILL.md"))
                frente = FrenteSkill.model_validate(datos)
                if frente.name != _nombre_logico(hija)[0]:
                    raise SkillError("E-SKL-002", "nombre distinto al de la carpeta")
                version = metadata.version
                descripcion = frente.description
                aprobador = metadata.aprobador
                fecha = metadata.fecha_aprobacion
                salidas = frente.salidas
            except (SkillError, ValidationError):
                valido = False
            resumenes.append(
                ResumenSkill(
                    nombre=_nombre_logico(hija)[0],
                    version=version,
                    descripcion=descripcion,
                    aprobador=aprobador,
                    fecha_aprobacion=fecha,
                    salidas=salidas,
                    ruta=str(hija),
                    origen=origen,
                    valido=valido,
                )
            )
    return resumenes


def skills_leer(
    skill: str,
    version: str | None = None,
    *,
    raiz: Path | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Devuelve los archivos de texto de una skill y el inventario de binarios.

    Solo lee skills aprobadas o borradores del ``user_id`` autenticado. El
    ``template.pptx`` no se devuelve en claro: se reporta nombre, tamaño y hash.
    """
    base = raiz_skills(raiz)
    ruta, origen = _ubicar_skill(base, skill, user_id=user_id)
    metadata = _cargar_metadata(ruta)
    if version is not None:
        if not VERSION_RE.fullmatch(version):
            raise SkillError("E-SKL-053", f"versión inválida '{version}'", "metadata.json")
        if version != metadata.version:
            raise SkillError(
                "E-SKL-053",
                f"versión {version} no disponible; en disco está {metadata.version}",
                "metadata.json",
            )

    datos, cuerpo = _partir_skill_md(_leer_texto(ruta / "SKILL.md"))
    frente = FrenteSkill.model_validate(datos)

    archivos: dict[str, str] = {}
    for nombre in ARCHIVOS_TEXTO:
        archivo = ruta / nombre
        if archivo.is_file():
            archivos[nombre] = _leer_texto(archivo)

    binarios = [
        {
            "nombre": archivo.name,
            "bytes": archivo.stat().st_size,
            "sha256": _hash_archivo(archivo),
        }
        for archivo in sorted(ruta.iterdir())
        if archivo.is_file() and archivo.suffix.lower() in ARCHIVOS_BINARIOS
    ]

    validacion = skill_validar(ruta, raiz=base)
    return {
        "metadata": metadata.model_dump(mode="json"),
        "frontmatter": frente.model_dump(by_alias=True),
        "cuerpo": cuerpo,
        "archivos": archivos,
        "binarios": binarios,
        "origen": origen,
        "validacion": {
            "valido": validacion.valido,
            "errores": [h.model_dump() for h in validacion.errores],
            "advertencias": [h.model_dump() for h in validacion.advertencias],
        },
    }


# ---------------------------------------------------------------------------
# Borradores, diff y versiones (RB-07, RB-08)
# ---------------------------------------------------------------------------

#: ``<nombre>-<MAJOR.MINOR.PATCH>``: carpeta de un borrador en ``borradores/{user_id}/``.
CARPETA_BORRADOR_RE = re.compile(
    r"^(?P<nombre>[a-z0-9][a-z0-9-]{1,63})-(?P<version>\d+\.\d+\.\d+)$"
)
Cambio = Literal["mayor", "menor", "parche"]
#: Claves de una métrica que definen su fórmula: cambiarlas es un cambio mayor.
_CLAVES_FORMULA = ("numerador", "denominador", "expresion")


def _nombre_logico(ruta: Path) -> tuple[str, str | None]:
    """Nombre de la skill y versión de la carpeta (solo en borradores ``<nombre>-<versión>``)."""
    if ruta.parent.parent.name == "borradores":
        coincidencia = CARPETA_BORRADOR_RE.fullmatch(ruta.name)
        if coincidencia:
            return coincidencia["nombre"], coincidencia["version"]
    return ruta.name, None


def siguiente_version(actual: str, cambio: Cambio) -> str:
    """SemVer: fórmula cambiada = mayor; campo, categoría o métrica nueva = menor; texto = parche."""
    if not VERSION_RE.fullmatch(actual):
        raise SkillError("E-SKL-053", f"versión inválida '{actual}'", "metadata.json")
    mayor, menor, parche = (int(parte) for parte in actual.split("."))
    if cambio == "mayor":
        return f"{mayor + 1}.0.0"
    if cambio == "menor":
        return f"{mayor}.{menor + 1}.0"
    return f"{mayor}.{menor}.{parche + 1}"


def _formula(metrica: dict[str, Any]) -> dict[str, Any]:
    return {clave: metrica.get(clave) for clave in _CLAVES_FORMULA}


def _leer_yaml_mapa(ruta: Path) -> dict[str, Any]:
    datos = yaml.safe_load(_leer_texto(ruta)) if ruta.is_file() else {}
    return datos if isinstance(datos, dict) else {}


def clasificar_cambio(aprobada: Path, borrador: Path) -> Cambio:
    """Qué tanto cambia el borrador respecto de la skill aprobada de la que salió."""
    antes = _leer_yaml_mapa(aprobada / "metrics.yaml")
    despues = _leer_yaml_mapa(borrador / "metrics.yaml")
    metricas_antes = antes.get("metricas") or {}
    metricas_despues = despues.get("metricas") or {}
    for nombre, metrica in metricas_antes.items():
        nueva = metricas_despues.get(nombre)
        if not isinstance(nueva, dict) or _formula(nueva) != _formula(metrica):
            return "mayor"
    for clave in ("acumulados", "filtro_exposicion"):
        if antes.get(clave) != despues.get(clave):
            return "mayor"
    if set(metricas_despues) - set(metricas_antes):
        return "menor"
    esquema_antes = json.loads(_leer_texto(aprobada / "schema.json"))
    esquema_despues = json.loads(_leer_texto(borrador / "schema.json"))
    if esquema_antes.get("columnas") != esquema_despues.get("columnas") or esquema_antes.get(
        "catalogos"
    ) != esquema_despues.get("catalogos"):
        return "menor"
    if _leer_yaml_mapa(aprobada / "charts.yaml") != _leer_yaml_mapa(borrador / "charts.yaml"):
        return "menor"
    return "parche"


def skill_diff(aprobada: Path, borrador: Path) -> dict[str, Any]:
    """Lo que ve el aprobador: diff unificado por archivo y resumen de campos y métricas."""
    aprobada, borrador = Path(aprobada).resolve(), Path(borrador).resolve()
    archivos: dict[str, str] = {}
    for nombre in ARCHIVOS_TEXTO:
        antes = (
            (aprobada / nombre).read_text(encoding="utf-8") if (aprobada / nombre).is_file() else ""
        )
        despues = (
            (borrador / nombre).read_text(encoding="utf-8") if (borrador / nombre).is_file() else ""
        )
        lineas = list(
            difflib.unified_diff(
                antes.replace("\r\n", "\n").splitlines(),
                despues.replace("\r\n", "\n").splitlines(),
                fromfile=f"aprobadas/{aprobada.name}/{nombre}",
                tofile=f"borradores/{borrador.name}/{nombre}",
                lineterm="",
            )
        )
        if lineas:
            archivos[nombre] = "\n".join(lineas)

    esquema_antes = json.loads(_leer_texto(aprobada / "schema.json"))
    esquema_despues = json.loads(_leer_texto(borrador / "schema.json"))
    columnas_antes = esquema_antes.get("columnas") or {}
    columnas_nuevas = sorted(set(esquema_despues.get("columnas") or {}) - set(columnas_antes))
    categorias: dict[str, list[str]] = {}
    for catalogo, valores in (esquema_despues.get("catalogos") or {}).items():
        previos = set((esquema_antes.get("catalogos") or {}).get(catalogo, []))
        nuevos = [v for v in valores if v not in previos]
        if nuevos:
            categorias[catalogo] = nuevos
    metricas_antes = _leer_yaml_mapa(aprobada / "metrics.yaml").get("metricas") or {}
    metricas_despues = _leer_yaml_mapa(borrador / "metrics.yaml").get("metricas") or {}
    return {
        "skill": _nombre_logico(borrador)[0],
        "version_actual": _cargar_metadata(aprobada).version,
        "version_propuesta": _cargar_metadata(borrador).version,
        "cambio": clasificar_cambio(aprobada, borrador),
        "archivos": archivos,
        "columnas_nuevas": columnas_nuevas,
        "categorias_nuevas": categorias,
        "metricas_nuevas": sorted(set(metricas_despues) - set(metricas_antes)),
        "metricas_cambiadas": sorted(
            n
            for n, m in metricas_antes.items()
            if n in metricas_despues and _formula(metricas_despues[n]) != _formula(m)
        ),
    }


class BorradorSkill(BaseModel):
    """Resultado de ``skill_proponer_borrador``."""

    nombre: str
    version: str
    version_base: str
    cambio: Cambio
    ruta: str
    base: str
    motivo: str
    validacion: dict[str, Any]
    diff: dict[str, Any]


def _escribir_json(ruta: Path, datos: dict[str, Any]) -> None:
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _actualizar_esquema(
    ruta: Path, columnas_nuevas: dict[str, dict[str, Any]], categorias_nuevas: dict[str, list[str]]
) -> None:
    esquema = json.loads(_leer_texto(ruta / "schema.json"))
    columnas = esquema.setdefault("columnas", {})
    catalogos = esquema.setdefault("catalogos", {})
    for columna, propuesta in columnas_nuevas.items():
        definicion = {k: v for k, v in propuesta.items() if k != "valores"}
        definicion.setdefault("descripcion", "Campo nuevo detectado en el paquete (RB-07)")
        columnas[columna] = definicion
        if propuesta.get("catalogo") and propuesta.get("valores"):
            catalogos[propuesta["catalogo"]] = [str(v) for v in propuesta["valores"]]
    for columna, valores in categorias_nuevas.items():
        nombre = (columnas.get(columna) or {}).get("catalogo")
        if not nombre:
            continue
        lista = catalogos.setdefault(nombre, [])
        lista.extend(str(v) for v in valores if str(v) not in lista)
    _escribir_json(ruta / "schema.json", esquema)


def _actualizar_metricas(ruta: Path, metricas_nuevas: dict[str, dict[str, Any]]) -> None:
    """Agrega métricas en el DSL cerrado; ``skill_validar`` las revisa después."""
    if not metricas_nuevas:
        return
    documento = _leer_yaml_mapa(ruta / "metrics.yaml")
    documento.setdefault("metricas", {}).update(metricas_nuevas)
    (ruta / "metrics.yaml").write_text(
        yaml.safe_dump(documento, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )


def _anotar_skill_md(
    ruta: Path, version: str, motivo: str, columnas: list[str], categorias: dict[str, list[str]]
) -> None:
    """Agrega al final de ``SKILL.md`` el historial del cambio (fuera de ``## Secciones``)."""
    lineas = ["", f"## Cambios propuestos en {version}", "", motivo.strip() or "Sin motivo."]
    if columnas:
        lineas.append("")
        lineas.append("Campos nuevos: " + ", ".join(columnas) + ".")
    for columna, valores in categorias.items():
        lineas.append(f"Categorías nuevas de {columna}: " + ", ".join(valores) + ".")
    texto = _leer_texto(ruta / "SKILL.md").rstrip("\n")
    (ruta / "SKILL.md").write_text(texto + "\n" + "\n".join(lineas) + "\n", encoding="utf-8")


def _actualizar_metadata(
    ruta: Path, *, version: str, autor: str, aprobador: str, cambios: str, fecha: date
) -> None:
    metadata = json.loads(_leer_texto(ruta / "metadata.json"))
    metadata.update(
        {
            "version": version,
            "autor": autor,
            "aprobador": aprobador,
            "fecha_aprobacion": fecha.isoformat(),
            "cambios": cambios,
            "hash_contenido": skill_hash_contenido(ruta),
            "hash_template": _hash_archivo(ruta / "template.pptx")
            if (ruta / "template.pptx").is_file()
            else None,
        }
    )
    _escribir_json(ruta / "metadata.json", metadata)


def skill_mas_parecida(columnas: set[str], raiz: Path | None = None) -> str:
    """La skill aprobada cuyo ``schema.json`` comparte más columnas con el paquete."""
    base = raiz_skills(raiz)
    mejor, puntos = "", -1
    for resumen in skills_listar(base):
        if not resumen.valido:
            continue
        esquema = json.loads(_leer_texto(Path(resumen.ruta) / "schema.json"))
        comunes = len(columnas & set(esquema.get("columnas") or {}))
        if comunes > puntos:
            mejor, puntos = resumen.nombre, comunes
    if not mejor:
        raise SkillError("E-SKL-001", "no hay skills aprobadas válidas para copiar")
    return mejor


def skill_proponer_borrador(
    base: str,
    user_id: str,
    *,
    motivo: str,
    columnas_nuevas: dict[str, dict[str, Any]] | None = None,
    categorias_nuevas: dict[str, list[str]] | None = None,
    metricas_nuevas: dict[str, dict[str, Any]] | None = None,
    raiz: Path | None = None,
    hoy: date | None = None,
) -> BorradorSkill:
    """Copia la skill aprobada ``base`` a ``borradores/{user_id}/<nombre>-<versión>/``.

    Actualiza ``schema.json`` (campos y categorías nuevas), ``metrics.yaml`` (métricas nuevas
    en el DSL), ``SKILL.md`` (historial del cambio) y ``metadata.json`` (versión propuesta,
    autor, ``aprobador = "pendiente"`` y hashes). Nunca escribe en ``aprobadas/`` (RB-07).
    """
    raiz_base = raiz_skills(raiz)
    _validar_nombre(base)
    _validar_usuario(user_id)
    aprobada = (raiz_base / "aprobadas" / base).resolve()
    if not aprobada.is_dir() or not _dentro_de(aprobada, raiz_base / "aprobadas"):
        raise SkillError("E-SKL-001", f"skill aprobada '{base}' no encontrada")
    version_base = _cargar_metadata(aprobada).version
    columnas_nuevas = dict(columnas_nuevas or {})
    categorias_nuevas = dict(categorias_nuevas or {})
    metricas_nuevas = dict(metricas_nuevas or {})
    if not (columnas_nuevas or categorias_nuevas or metricas_nuevas):
        raise SkillError("E-SKL-070", "no hay cambios que proponer")

    # La versión final se decide con el borrador escrito; se arma en una carpeta temporal.
    carpeta_usuario = raiz_base / "borradores" / user_id
    carpeta_usuario.mkdir(parents=True, exist_ok=True)
    temporal = carpeta_usuario / f".{base}-{uuid.uuid4().hex[:8]}"
    shutil.copytree(aprobada, temporal, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    try:
        _actualizar_esquema(temporal, columnas_nuevas, categorias_nuevas)
        _actualizar_metricas(temporal, metricas_nuevas)
        cambio = clasificar_cambio(aprobada, temporal)
        version = siguiente_version(version_base, cambio)
        destino = carpeta_usuario / f"{base}-{version}"
        if destino.exists():
            raise SkillError(
                "E-SKL-071", f"ya existe el borrador {destino.name}; apruébalo o descártalo"
            )
        _anotar_skill_md(temporal, version, motivo, sorted(columnas_nuevas), categorias_nuevas)
        _actualizar_metadata(
            temporal,
            version=version,
            autor=user_id,
            aprobador="pendiente",
            cambios=motivo.strip() or "Cambio propuesto",
            fecha=hoy or date.today(),
        )
        temporal.rename(destino)
    except BaseException:
        shutil.rmtree(temporal, ignore_errors=True)
        raise

    validacion = skill_validar(destino, raiz=raiz_base)
    return BorradorSkill(
        nombre=base,
        version=version,
        version_base=version_base,
        cambio=cambio,
        ruta=str(destino),
        base=str(aprobada),
        motivo=motivo,
        validacion=validacion.model_dump(mode="json"),
        diff=skill_diff(aprobada, destino),
    )


HERRAMIENTA_POR_FORMATO = {"pptx": "pptx_ensamblar", "docx": "docx_ensamblar"}
VERSION_SKILL_NUEVA = "1.0.0"


def _reescribir_frente(ruta: Path, cambios: dict[str, Any]) -> None:
    """Actualiza el encabezado YAML de ``SKILL.md`` y conserva el cuerpo tal cual."""
    datos, cuerpo = _partir_skill_md(_leer_texto(ruta / "SKILL.md"))
    datos.update(cambios)
    encabezado = yaml.safe_dump(datos, allow_unicode=True, sort_keys=False, width=100)
    (ruta / "SKILL.md").write_text(
        f"---\n{encabezado}---\n{cuerpo.lstrip(chr(10))}", encoding="utf-8"
    )


def _titulo_de(nombre: str) -> str:
    return nombre.replace("-", " ").capitalize()


def skill_derivar(
    base: str,
    nombre: str,
    user_id: str,
    *,
    motivo: str,
    formato: Literal["pptx", "docx"] | None = None,
    raiz: Path | None = None,
    hoy: date | None = None,
) -> BorradorSkill:
    """Pide una skill nueva: copia la aprobada ``base`` como ``nombre`` en un borrador.

    El borrador queda en ``borradores/{user_id}/<nombre>-1.0.0/`` con su propio nombre, el
    formato pedido (presentación o reporte Word), el motivo en ``SKILL.md`` y
    ``aprobador = "pendiente"``. Hereda métricas, gráficas, esquema y pruebas de la base, así
    que pasa por las mismas validaciones y por la aprobación del ``lider_riesgo`` (S-09).
    Nunca escribe en ``aprobadas/``.
    """
    raiz_base = raiz_skills(raiz)
    _validar_nombre(base)
    _validar_nombre(nombre)
    _validar_usuario(user_id)
    if not motivo or not motivo.strip():
        raise SkillError("E-SKL-070", "falta el motivo de la skill nueva")
    aprobada = (raiz_base / "aprobadas" / base).resolve()
    if not aprobada.is_dir() or not _dentro_de(aprobada, raiz_base / "aprobadas"):
        raise SkillError("E-SKL-001", f"skill aprobada '{base}' no encontrada")
    if (raiz_base / "aprobadas" / nombre).exists():
        raise SkillError("E-SKL-077", f"ya existe una skill aprobada llamada '{nombre}'")
    if formato is not None and formato not in HERRAMIENTA_POR_FORMATO:
        raise SkillError("E-SKL-005", f"formato no soportado '{formato}'")

    carpeta_usuario = raiz_base / "borradores" / user_id
    destino = carpeta_usuario / f"{nombre}-{VERSION_SKILL_NUEVA}"
    if destino.exists():
        raise SkillError(
            "E-SKL-071", f"ya existe el borrador {destino.name}; apruébalo o descártalo"
        )
    carpeta_usuario.mkdir(parents=True, exist_ok=True)
    temporal = carpeta_usuario / f".{nombre}-{uuid.uuid4().hex[:8]}"
    shutil.copytree(aprobada, temporal, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    try:
        datos, _ = _partir_skill_md(_leer_texto(temporal / "SKILL.md"))
        frente = FrenteSkill.model_validate(datos)
        formato_base = skill_formato_principal(aprobada)
        destino_formato = formato or formato_base
        salidas = [destino_formato, *(s for s in frente.salidas if s not in FORMATOS_DOCUMENTO)]
        herramientas = [
            HERRAMIENTA_POR_FORMATO[destino_formato] if h in HERRAMIENTA_POR_FORMATO.values() else h
            for h in frente.allowed_tools
        ]
        _reescribir_frente(
            temporal,
            {
                "name": nombre,
                "allowed-tools": " ".join(dict.fromkeys(herramientas)),
                "salidas": salidas,
            },
        )
        cuerpo = _leer_texto(temporal / "SKILL.md")
        lineas = cuerpo.split("\n")
        for indice, linea in enumerate(lineas):
            if linea.startswith("# "):
                lineas[indice] = f"# {_titulo_de(nombre)}"
                break
        (temporal / "SKILL.md").write_text("\n".join(lineas), encoding="utf-8")
        metricas = temporal / "metrics.yaml"
        if metricas.is_file():
            texto = _leer_texto(metricas)
            metricas.write_text(
                re.sub(r"(?m)^skill:\s*\S+\s*$", f"skill: {nombre}", texto), encoding="utf-8"
            )
        if destino_formato != "pptx":
            (temporal / "template.pptx").unlink(missing_ok=True)
        _anotar_skill_md(temporal, VERSION_SKILL_NUEVA, motivo, [], {})
        metadata = json.loads(_leer_texto(temporal / "metadata.json"))
        metadata.update({"name": nombre, "salidas": salidas})
        (temporal / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        _actualizar_metadata(
            temporal,
            version=VERSION_SKILL_NUEVA,
            autor=user_id,
            aprobador="pendiente",
            cambios=motivo.strip(),
            fecha=hoy or date.today(),
        )
        temporal.rename(destino)
    except BaseException:
        shutil.rmtree(temporal, ignore_errors=True)
        raise

    validacion = skill_validar(destino, raiz=raiz_base)
    diff = skill_diff(aprobada, destino)
    diff.update({"version_actual": None, "cambio": "nueva", "base": base})
    return BorradorSkill(
        nombre=nombre,
        version=VERSION_SKILL_NUEVA,
        version_base=_cargar_metadata(aprobada).version,
        cambio="menor",
        ruta=str(destino),
        base=str(aprobada),
        motivo=motivo,
        validacion=validacion.model_dump(mode="json"),
        diff=diff,
    )


# ---------------------------------------------------------------------------
# Pruebas, promoción y reversión (RB-08)
# ---------------------------------------------------------------------------


class ResultadoPrueba(BaseModel):
    """Salida de ``skillctl test``: código y las últimas líneas de pytest."""

    codigo: int
    salida: str = ""

    @property
    def ok(self) -> bool:
        return self.codigo == 0


def skill_probar(ruta: Path, *, timeout_s: float = 300) -> ResultadoPrueba:
    """``skillctl test``: corre las pruebas de ``<skill>/tests`` con pytest.

    Sin carpeta ``tests/`` no hay nada que probar y el resultado es un error: una skill que se
    va a aprobar debe traer pruebas (Manual §4.9.3, paso 7).
    """
    ruta = Path(ruta).expanduser().resolve()
    pruebas = ruta / "tests"
    if not pruebas.is_dir():
        return ResultadoPrueba(codigo=4, salida=f"falta la carpeta {pruebas.name}/")
    raiz = next(
        (
            carpeta
            for carpeta in Path(__file__).resolve().parents
            if (carpeta / "pyproject.toml").is_file()
        ),
        None,
    )
    comando = [sys.executable, "-m", "pytest", str(pruebas), "-q", "-p", "no:cacheprovider"]
    if raiz is not None:
        comando.extend(["-c", str(raiz / "pyproject.toml")])
    try:
        proceso = subprocess.run(
            comando,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
            cwd=raiz,
        )
    except subprocess.TimeoutExpired:
        return ResultadoPrueba(codigo=124, salida=f"las pruebas excedieron {timeout_s:g} s")
    salida = (proceso.stdout or "") + (proceso.stderr or "")
    return ResultadoPrueba(codigo=proceso.returncode, salida=salida[-4000:])


class Versionador(Protocol):
    """Guarda en el control de versiones la carpeta de una skill aprobada."""

    def etiqueta_existe(self, etiqueta: str) -> bool: ...

    def confirmar(self, ruta: Path, mensaje: str, etiqueta: str | None) -> str: ...

    def restaurar(self, ruta: Path, etiqueta: str) -> None: ...


class GitVersionador:
    """Commit y etiqueta con ``git``, solo sobre la carpeta de la skill.

    ``git commit --only`` deja fuera cualquier otro cambio del árbol de trabajo: aprobar una
    skill nunca se lleva archivos ajenos. El commit usa la identidad configurada en el repo.
    """

    def __init__(self, repo: Path, *, git: str = "git") -> None:
        self.repo = Path(repo).resolve()
        self.git = git

    @classmethod
    def desde(cls, ruta: Path) -> GitVersionador:
        proceso = subprocess.run(
            ["git", "-C", str(ruta), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
        if proceso.returncode != 0:
            raise SkillError("E-SKL-075", f"{ruta} no está en un repositorio git")
        return cls(Path(proceso.stdout.strip()))

    def _git(self, *argumentos: str) -> str:
        proceso = subprocess.run(
            [self.git, "-C", str(self.repo), *argumentos],
            capture_output=True,
            text=True,
            check=False,
        )
        if proceso.returncode != 0:
            detalle = (proceso.stderr or proceso.stdout).strip()[:500]
            raise SkillError("E-SKL-075", f"git {argumentos[0]} falló: {detalle}")
        return proceso.stdout.strip()

    def _relativa(self, ruta: Path) -> str:
        return Path(ruta).resolve().relative_to(self.repo).as_posix()

    def etiqueta_existe(self, etiqueta: str) -> bool:
        return bool(self._git("tag", "--list", etiqueta))

    def confirmar(self, ruta: Path, mensaje: str, etiqueta: str | None) -> str:
        relativa = self._relativa(ruta)
        self._git("add", "--all", "--", relativa)
        self._git("commit", "--only", "--quiet", "-m", mensaje, "--", relativa)
        if etiqueta:
            self._git("tag", "--annotate", etiqueta, "-m", mensaje.splitlines()[0])
        return self._git("rev-parse", "HEAD")

    def restaurar(self, ruta: Path, etiqueta: str) -> None:
        relativa = self._relativa(ruta)
        shutil.rmtree(ruta, ignore_errors=True)
        self._git("checkout", etiqueta, "--", relativa)


#: Aprobaciones hechas sin git (API en Compose) que esperan su commit y etiqueta desde el host.
PENDIENTES_GIT = ".pendientes-git.jsonl"


class RegistroVersionador:
    """Versionador para donde no hay git ni repo (la API en Compose).

    La skill aprobada queda en ``aprobadas/`` con aprobador, fecha y ``hash_contenido`` igual
    que con git; el commit y la etiqueta se anotan en ``aprobadas/.pendientes-git.jsonl`` y se
    crean después en el host con ``python -m basecards.herramientas.skills etiquetar``. Así el
    contenedor nunca escribe en el repositorio.
    """

    def __init__(self, raiz: Path) -> None:
        self.raiz = Path(raiz).resolve()
        self.archivo = self.raiz / "aprobadas" / PENDIENTES_GIT

    def pendientes(self) -> list[dict[str, str]]:
        if not self.archivo.is_file():
            return []
        lineas = self.archivo.read_text(encoding="utf-8").splitlines()
        return [json.loads(linea) for linea in lineas if linea.strip()]

    def etiqueta_existe(self, etiqueta: str) -> bool:
        return any(p.get("etiqueta") == etiqueta for p in self.pendientes())

    def confirmar(self, ruta: Path, mensaje: str, etiqueta: str | None) -> str:
        registro = {
            "ruta": Path(ruta).resolve().relative_to(self.raiz).as_posix(),
            "mensaje": mensaje,
            "etiqueta": etiqueta or "",
            "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        self.archivo.parent.mkdir(parents=True, exist_ok=True)
        with self.archivo.open("a", encoding="utf-8") as salida:
            salida.write(json.dumps(registro, ensure_ascii=False) + "\n")
        return "pendiente-git"

    def restaurar(self, ruta: Path, etiqueta: str) -> None:
        raise SkillError(
            "E-SKL-075", "revertir una skill necesita git: hazlo desde el host con el repositorio"
        )


def versionador_desde_entorno(raiz: Path | None = None) -> Versionador | None:
    """``RegistroVersionador`` con ``BASECARDS_SKILLS_GIT=no``; si no, None (git del repo)."""
    if os.environ.get("BASECARDS_SKILLS_GIT", "").strip().lower() in {"no", "0", "false"}:
        return RegistroVersionador(raiz_skills(raiz))
    return None


def etiquetar_pendientes(
    raiz: Path | None = None, *, versionador: Versionador | None = None
) -> list[str]:
    """Hace en el host el commit y la etiqueta de cada aprobación anotada sin git.

    Devuelve las etiquetas creadas. Las que ya existen se saltan; las que fallan se quedan
    en el registro para el siguiente intento.
    """
    raiz_base = raiz_skills(raiz)
    registro = RegistroVersionador(raiz_base)
    pendientes = registro.pendientes()
    if not pendientes:
        return []
    git = versionador or GitVersionador.desde(raiz_base)
    creadas: list[str] = []
    restantes: list[dict[str, str]] = []
    for pendiente in pendientes:
        etiqueta = pendiente.get("etiqueta") or None
        try:
            if etiqueta and git.etiqueta_existe(etiqueta):
                continue
            git.confirmar(raiz_base / pendiente["ruta"], pendiente["mensaje"], etiqueta)
        except SkillError:
            restantes.append(pendiente)
            continue
        if etiqueta:
            creadas.append(etiqueta)
    if restantes:
        registro.archivo.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in restantes),
            encoding="utf-8",
        )
    else:
        registro.archivo.unlink(missing_ok=True)
    return creadas


class PromocionSkill(BaseModel):
    """Resultado de ``skill_promover``."""

    nombre: str
    version: str
    ruta: str
    etiqueta: str
    commit: str | None
    hash_contenido: str
    aprobador: str
    ya_promovida: bool = False


def etiqueta_skill(nombre: str, version: str) -> str:
    return f"skill/{nombre}@{version}"


def _version_tupla(version: str) -> tuple[int, int, int]:
    mayor, menor, parche = (int(parte) for parte in version.split("."))
    return mayor, menor, parche


def skill_promover(
    borrador: Path,
    aprobador: str,
    *,
    raiz: Path | None = None,
    versionador: Versionador | None = None,
    hoy: date | None = None,
    permitir_autor: bool = False,
) -> PromocionSkill:
    """Mueve el borrador aprobado a ``aprobadas/<nombre>/`` y lo versiona (RB-08).

    Escribe aprobador y fecha en ``metadata.json``, recalcula ``hash_contenido``, hace un
    commit solo con la carpeta de la skill y la etiqueta ``skill/<nombre>@<versión>``.

    Es idempotente: si la versión ya está aprobada con el mismo contenido, no vuelve a
    mover ni a etiquetar (la reanudación del grafo no duplica efectos). Si git falla, la
    versión aprobada anterior se restaura.
    """
    raiz_base = raiz_skills(raiz)
    ruta = Path(borrador).expanduser().resolve()
    nombre, version = _nombre_logico(ruta)
    if version is None or not _dentro_de(ruta, raiz_base / "borradores"):
        raise SkillError("E-SKL-060", f"{ruta} no es un borrador de {raiz_base / 'borradores'}")
    _validar_usuario(aprobador)
    destino = raiz_base / "aprobadas" / nombre
    etiqueta = etiqueta_skill(nombre, version)
    versionador = versionador or GitVersionador.desde(raiz_base)

    if not ruta.is_dir():
        if destino.is_dir() and _cargar_metadata(destino).version == version:
            metadata = _cargar_metadata(destino)
            return PromocionSkill(
                nombre=nombre,
                version=version,
                ruta=str(destino),
                etiqueta=etiqueta,
                commit=None,
                hash_contenido=metadata.hash_contenido,
                aprobador=metadata.aprobador,
                ya_promovida=True,
            )
        raise SkillError("E-SKL-001", f"no existe el borrador {ruta}")

    metadata = _cargar_metadata(ruta)
    if metadata.autor == aprobador and not permitir_autor:
        raise SkillError("E-SKL-074", "quien propuso la skill no puede aprobarla (S-09)")
    validacion = skill_validar(ruta, raiz=raiz_base)
    if not validacion.valido:
        raise SkillError(
            "E-SKL-073", f"el borrador no valida: {[h.codigo for h in validacion.errores]}"
        )
    if destino.is_dir():
        vigente = _cargar_metadata(destino).version
        if _version_tupla(version) <= _version_tupla(vigente):
            raise SkillError(
                "E-SKL-072",
                f"la versión {version} no es mayor que la aprobada {vigente}; vuelve a proponer",
            )
    if versionador.etiqueta_existe(etiqueta):
        raise SkillError("E-SKL-072", f"la etiqueta {etiqueta} ya existe")

    _actualizar_metadata(
        ruta,
        version=version,
        autor=metadata.autor,
        aprobador=aprobador,
        cambios=metadata.cambios,
        fecha=hoy or date.today(),
    )
    respaldo = destino.with_name(f".{nombre}-respaldo-{uuid.uuid4().hex[:8]}")
    if destino.is_dir():
        destino.rename(respaldo)
    ruta.rename(destino)
    mensaje = (
        f"feat(skills): aprobar {nombre}@{version}\n\n"
        f"Aprobó {aprobador} (lider_riesgo). Propuso {metadata.autor}.\n"
        f"Motivo: {metadata.cambios}"
    )
    try:
        commit = versionador.confirmar(destino, mensaje, etiqueta)
    except BaseException:
        destino.rename(ruta)
        if respaldo.is_dir():
            respaldo.rename(destino)
        raise
    shutil.rmtree(respaldo, ignore_errors=True)
    return PromocionSkill(
        nombre=nombre,
        version=version,
        ruta=str(destino),
        etiqueta=etiqueta,
        commit=commit,
        hash_contenido=_cargar_metadata(destino).hash_contenido,
        aprobador=aprobador,
    )


def skill_revertir(
    nombre: str,
    version: str,
    *,
    motivo: str,
    raiz: Path | None = None,
    versionador: Versionador | None = None,
) -> str:
    """Vuelve ``aprobadas/<nombre>/`` a la etiqueta ``skill/<nombre>@<versión>`` (RB-08).

    La reversión es un commit nuevo; el historial y las etiquetas no se reescriben.
    """
    raiz_base = raiz_skills(raiz)
    _validar_nombre(nombre)
    if not VERSION_RE.fullmatch(version):
        raise SkillError("E-SKL-053", f"versión inválida '{version}'")
    versionador = versionador or GitVersionador.desde(raiz_base)
    etiqueta = etiqueta_skill(nombre, version)
    if not versionador.etiqueta_existe(etiqueta):
        raise SkillError("E-SKL-076", f"no existe la etiqueta {etiqueta}")
    destino = raiz_base / "aprobadas" / nombre
    versionador.restaurar(destino, etiqueta)
    return versionador.confirmar(
        destino, f"revert(skills): volver {nombre} a {version}\n\n{motivo}", None
    )


def skill_descartar_borrador(borrador: Path, *, raiz: Path | None = None) -> Path:
    """Aparta un borrador rechazado a ``borradores/{user_id}/.descartados/`` (queda de evidencia).

    ``skills_listar`` no lee carpetas que empiezan con punto, así que ya no se ofrece.
    """
    raiz_base = raiz_skills(raiz)
    ruta = Path(borrador).expanduser().resolve()
    if _nombre_logico(ruta)[1] is None or not _dentro_de(ruta, raiz_base / "borradores"):
        raise SkillError("E-SKL-060", f"{ruta} no es un borrador de {raiz_base / 'borradores'}")
    descartados = ruta.parent / ".descartados"
    if not ruta.is_dir():
        previos = sorted(descartados.glob(f"{ruta.name}-*"))
        if previos:
            return previos[-1]
        raise SkillError("E-SKL-001", f"no existe el borrador {ruta}")
    descartados.mkdir(exist_ok=True)
    destino = descartados / f"{ruta.name}-{uuid.uuid4().hex[:8]}"
    ruta.rename(destino)
    return destino


# ---------------------------------------------------------------------------
# CLI (compatible con skillctl validate del sandbox)
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m basecards.herramientas.skills",
        description="Lista y valida skills del catálogo Base Cards.",
    )
    subcomandos = parser.add_subparsers(dest="comando", required=True)

    validar = subcomandos.add_parser("validate", help="Valida una skill")
    validar.add_argument("ruta", type=Path)

    probar = subcomandos.add_parser("test", help="Corre las pruebas de la skill (tests/)")
    probar.add_argument("ruta", type=Path)

    etiquetar = subcomandos.add_parser(
        "etiquetar", help="Commit y etiqueta de las skills aprobadas en Docker (sin git)"
    )
    etiquetar.add_argument("--raiz", type=Path, default=None)

    listar = subcomandos.add_parser("list", help="Lista skills aprobadas")
    listar.add_argument("--raiz", type=Path, default=None)
    listar.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)

    if args.comando == "validate":
        resultado = skill_validar(args.ruta)
        print(resultado.resumen())
        return 0 if resultado.valido else 1

    if args.comando == "etiquetar":
        creadas = etiquetar_pendientes(args.raiz)
        quedan = RegistroVersionador(raiz_skills(args.raiz)).pendientes()
        for etiqueta in creadas:
            print(f"creada {etiqueta}")
        if quedan:
            print(f"quedan {len(quedan)} pendientes; revisa que git funcione en este repo")
        elif not creadas:
            print("no hay aprobaciones pendientes de etiquetar")
        return 1 if quedan else 0

    if args.comando == "test":
        prueba = skill_probar(args.ruta)
        print(prueba.salida)
        return prueba.codigo

    resumenes = skills_listar(args.raiz)
    if args.json:
        print(
            json.dumps(
                [r.model_dump(mode="json") for r in resumenes],
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        for resumen in resumenes:
            estado = "" if resumen.valido else " [inválida]"
            print(f"{resumen.nombre} {resumen.version or '?'}{estado}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
