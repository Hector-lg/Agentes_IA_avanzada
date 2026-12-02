"""Bitácora append-only con cadena de hashes (RP-07, RNF-04, Manual §4.5).

Cada fila guarda ``hash = sha256(hash_anterior ‖ contenido)``. El contenido es
JSON canónico, sin el campo ``hash``. ``CadenaMemoria`` es el backend por
defecto (tests y cuando Postgres no está). ``CadenaPostgres`` serializa las
inserciones con ``pg_advisory_xact_lock`` para que la cadena no se bifurque.

Presidio no está en esta etapa: ``registrar_enmascarador`` es el punto de
extensión. La exportación al SIEM tampoco: ``exportar_jsonl`` deja el formato.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

HASH_INICIAL = "sha256:" + "0" * 64
_TOPE_RESUMEN = 200
_LLAVE_CANDADO = 872012
_FUERA_DEL_HASH = frozenset({"hash", "hash_anterior", "id"})
_SUSTITUTO = "***"
_CLAVES_SENSIBLES = frozenset(
    {
        "password",
        "token",
        "secret",
        "authorization",
        "pan",
        "cuenta",
        "clabe",
    }
)

Enmascarador = Callable[[Any], Any]

_estado = threading.Lock()
_enmascaradores: list[Enmascarador] = []
_fallos_postgres: set[str] = set()
_en_herramienta: ContextVar[bool] = ContextVar("auditoria_en_herramienta", default=False)


@dataclass(frozen=True)
class FilaRota:
    """Primera fila cuya cadena no cierra. ``indice`` empieza en 0."""

    indice: int
    id: int | None
    motivo: str


class CadenaMemoria:
    """Cadena en el proceso. El candado evita dos puntas con el mismo anterior."""

    def __init__(self) -> None:
        self._candado = threading.Lock()
        self._filas: list[dict[str, Any]] = []

    def comprobar(self) -> None:
        """No hay tabla que comprobar."""

    def registrar(self, evento: Mapping[str, Any]) -> dict[str, Any]:
        with self._candado:
            anterior = self._filas[-1]["hash"] if self._filas else HASH_INICIAL
            fila = preparar_fila(evento, anterior)
            fila["id"] = len(self._filas) + 1
            self._filas.append(copy.deepcopy(fila))
            return copy.deepcopy(fila)

    def filas(self) -> list[dict[str, Any]]:
        with self._candado:
            return copy.deepcopy(self._filas)

    def consultar(self, **criterios: Any) -> dict[str, Any]:
        return _pagina(self.filas(), **criterios)


class CadenaPostgres:
    """Tabla ``auditoria``. El candado de la transacción ordena a los escritores."""

    def __init__(self, url: str) -> None:
        self.url = _url_libpq(url)

    def _conectar(self) -> psycopg.Connection:
        return psycopg.connect(self.url, connect_timeout=2)

    def comprobar(self) -> None:
        with self._conectar() as conn:
            conn.execute("SELECT 1 FROM auditoria LIMIT 0")

    def registrar(self, evento: Mapping[str, Any]) -> dict[str, Any]:
        with self._conectar() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (_LLAVE_CANDADO,))
                cur.execute("SELECT hash FROM auditoria ORDER BY id DESC LIMIT 1")
                previo = cur.fetchone()
                anterior = HASH_INICIAL if previo is None else previo[0]
                fila = preparar_fila(evento, anterior)
                contenido = fila["contenido"]
                decision = contenido["decision"]
                cur.execute(
                    """
                    INSERT INTO auditoria (
                        fecha, run_id, usuario, agente, actuando_por, herramienta,
                        entrada_resumen, salida_resumen, hash_entrada, hash_salida,
                        permitida, codigo, mensaje, contenido, hash_anterior, hash
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s
                    ) RETURNING id
                    """,
                    (
                        contenido["fecha"],
                        contenido["run_id"],
                        contenido["usuario"],
                        contenido["agente"],
                        contenido["actuando_por"],
                        contenido["herramienta"],
                        contenido["entrada_resumen"],
                        contenido["salida_resumen"],
                        contenido["hash_entrada"],
                        contenido["hash_salida"],
                        decision["permitida"],
                        decision["codigo"],
                        decision["mensaje"],
                        Jsonb(contenido),
                        fila["hash_anterior"],
                        fila["hash"],
                    ),
                )
                fila["id"] = cur.fetchone()[0]
            conn.commit()
        return fila

    def filas(self) -> list[dict[str, Any]]:
        with self._conectar() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SELECT id, contenido, hash_anterior, hash FROM auditoria ORDER BY id")
            salida: list[dict[str, Any]] = []
            for fila in cur.fetchall():
                contenido = fila["contenido"]
                if isinstance(contenido, str):
                    contenido = json.loads(contenido)
                salida.append(
                    {
                        "id": fila["id"],
                        "contenido": contenido,
                        "hash_anterior": fila["hash_anterior"],
                        "hash": fila["hash"],
                    }
                )
            return salida

    def consultar(self, **criterios: Any) -> dict[str, Any]:
        limite = _limite(criterios.get("limite", 50))
        desde_id = criterios.get("desde_id")
        condiciones: list[str] = []
        parametros: list[Any] = []
        if isinstance(desde_id, int):
            condiciones.append("id < %s")
            parametros.append(desde_id)
        usuario = criterios.get("usuario")
        if isinstance(usuario, str) and usuario:
            condiciones.append("usuario = %s")
            parametros.append(usuario)
        agente = criterios.get("agente")
        if isinstance(agente, str) and agente:
            condiciones.append("agente ILIKE %s ESCAPE '\\'")
            parametros.append(_like(agente))
        desde = _en_utc(criterios.get("desde"))
        if desde is not None:
            condiciones.append("fecha >= %s")
            parametros.append(desde)
        hasta = _en_utc(criterios.get("hasta"))
        if hasta is not None:
            condiciones.append("fecha <= %s")
            parametros.append(hasta)
        where = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
        consulta = f"""
            SELECT id, contenido, hash_anterior, hash
            FROM auditoria
            {where}
            ORDER BY id DESC
            LIMIT %s
        """
        with self._conectar() as conn, conn.cursor(row_factory=dict_row) as cur:
            cur.execute(consulta, (*parametros, limite + 1))
            crudas = list(cur.fetchall())
        return _pagina_cruda(crudas, limite)


_memoria = CadenaMemoria()
_backend: CadenaMemoria | CadenaPostgres | None = None


def _url_libpq(url: str) -> str:
    """Quita el dialecto de SQLAlchemy. psycopg solo entiende ``postgresql://``."""
    for origen in ("postgresql+psycopg://", "postgres+psycopg://"):
        if url.startswith(origen):
            return "postgresql://" + url[len(origen) :]
    return url


def contenido_canonico(contenido: Mapping[str, Any]) -> str:
    """JSON estable: claves ordenadas, sin espacios, sin ``hash`` ni ``id``."""
    cuerpo = {clave: valor for clave, valor in contenido.items() if clave not in _FUERA_DEL_HASH}
    return json.dumps(
        cuerpo, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    )


def calcular_hash(hash_anterior: str, contenido: Mapping[str, Any]) -> str:
    """``sha256:`` del anterior concatenado con el contenido canónico."""
    datos = (hash_anterior + contenido_canonico(contenido)).encode("utf-8")
    return "sha256:" + hashlib.sha256(datos).hexdigest()


def hash_contenido(valor: Any) -> str:
    """Hash del valor completo, antes de resumirlo."""
    if isinstance(valor, str):
        crudo = valor
    else:
        crudo = json.dumps(
            valor, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
        )
    return "sha256:" + hashlib.sha256(crudo.encode("utf-8")).hexdigest()


def resumir(valor: Any, maximo: int = _TOPE_RESUMEN) -> str:
    """Texto corto para la fila. El hash guarda el contenido completo."""
    if isinstance(valor, str):
        texto = valor
    else:
        texto = json.dumps(valor, ensure_ascii=False, sort_keys=True, default=str)
    if len(texto) <= maximo:
        return texto
    if maximo <= 3:
        return texto[:maximo]
    return texto[: maximo - 3] + "..."


def _es_sensible(clave: Any) -> bool:
    return isinstance(clave, str) and clave.lower() in _CLAVES_SENSIBLES


def _enmascarar_defecto(dato: Any) -> Any:
    if isinstance(dato, Mapping):
        return {
            clave: _SUSTITUTO if _es_sensible(clave) else _enmascarar_defecto(valor)
            for clave, valor in dato.items()
        }
    if isinstance(dato, list | tuple):
        return [_enmascarar_defecto(item) for item in dato]
    return dato


def registrar_enmascarador(enmascarador: Enmascarador) -> None:
    """Punto de extensión. Presidio se engancha aquí cuando exista."""
    with _estado:
        _enmascaradores.append(enmascarador)


def enmascarar(dato: Any) -> Any:
    """Aplica el enmascarado por defecto y luego los ganchos registrados."""
    dato = _enmascarar_defecto(dato)
    with _estado:
        extras = list(_enmascaradores)
    for extra in extras:
        dato = extra(dato)
    return dato


def frase_agente(agente: str | None, usuario: str | None) -> str:
    """Texto que pide el Manual: agente X actuando en nombre de usuario Y."""
    nombre = (agente or "").strip()
    quien = (usuario or "").strip() or "desconocido"
    if nombre.startswith("agente ") and "actuando en nombre de" in nombre:
        return nombre
    return f"agente {nombre or 'desconocido'} actuando en nombre de usuario {quien}"


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def _decision(evento: Mapping[str, Any]) -> dict[str, Any]:
    cruda = evento.get("decision")
    if isinstance(cruda, Mapping):
        return {
            "permitida": bool(cruda.get("permitida")),
            "codigo": str(cruda.get("codigo") or ""),
            "mensaje": str(cruda.get("mensaje") or ""),
        }
    return {
        "permitida": bool(evento.get("permitida")),
        "codigo": str(evento.get("codigo") or ""),
        "mensaje": str(evento.get("mensaje") or ""),
    }


def preparar_fila(evento: Mapping[str, Any], hash_anterior: str) -> dict[str, Any]:
    """Arma contenido, eslabón y hash. No incluye ``id``: lo pone quien inserta."""
    usuario = _texto(evento.get("usuario") if "usuario" in evento else evento.get("user_id"))
    entrada = enmascarar(evento.get("entrada"))
    salida = enmascarar(evento.get("salida"))
    contenido: dict[str, Any] = {
        "fecha": datetime.now(UTC).isoformat(timespec="seconds"),
        "run_id": _texto(evento.get("run_id")),
        "usuario": usuario,
        "agente": frase_agente(_texto(evento.get("agente")), usuario),
        "actuando_por": _texto(evento.get("actuando_por")),
        "herramienta": _texto(evento.get("herramienta")),
        "entrada_resumen": resumir(entrada),
        "salida_resumen": resumir(salida),
        "hash_entrada": hash_contenido(entrada),
        "hash_salida": hash_contenido(salida),
        "decision": _decision(evento),
    }
    return {
        "contenido": contenido,
        "hash_anterior": hash_anterior,
        "hash": calcular_hash(hash_anterior, contenido),
    }


def backend_activo() -> CadenaMemoria | CadenaPostgres:
    with _estado:
        return _backend if _backend is not None else _memoria


def usar_backend(cadena: CadenaMemoria | CadenaPostgres | None) -> None:
    """``None`` vuelve a la cadena en memoria que ya estaba."""
    global _backend
    with _estado:
        _backend = cadena


def usar_postgres(url: str, *, reintentar: bool = False) -> bool:
    """Cambia el backend si la tabla existe. Si no, sigue en memoria.

    No imprime la URL: puede traer la contraseña. Un fallo queda recordado
    para no volver a esperar la conexión en cada arranque de las pruebas.
    """
    if not url:
        return False
    if not reintentar and url in _fallos_postgres:
        return False
    try:
        cadena = CadenaPostgres(url)
        cadena.comprobar()
    except Exception:  # noqa: BLE001 - sin tabla o sin conexión se queda en memoria
        _fallos_postgres.add(url)
        return False
    usar_backend(cadena)
    _fallos_postgres.discard(url)
    return True


def reiniciar_auditoria() -> None:
    """Vacía la cadena en memoria, olvida Postgres y quita enmascaradores extra."""
    global _memoria, _backend
    with _estado:
        _memoria = CadenaMemoria()
        _backend = None
        _enmascaradores.clear()


def registrar(evento: Mapping[str, Any]) -> dict[str, Any]:
    """Inserta un evento ya enmascarado. No actualiza ni borra."""
    return backend_activo().registrar(evento)


def filas() -> list[dict[str, Any]]:
    """Copia de la cadena, de la más vieja a la más nueva."""
    return backend_activo().filas()


def consultar(
    *,
    usuario: str | None = None,
    agente: str | None = None,
    desde: datetime | None = None,
    hasta: datetime | None = None,
    limite: int = 50,
    desde_id: int | None = None,
) -> dict[str, Any]:
    """Página de la bitácora, de la fila más nueva a la más vieja.

    ``desde_id`` es el cursor: la página siguiente trae ids menores. ``siguiente_id``
    es ``None`` cuando no hay más filas.
    """
    return backend_activo().consultar(
        usuario=usuario,
        agente=agente,
        desde=desde,
        hasta=hasta,
        limite=limite,
        desde_id=desde_id,
    )


def _limite(valor: Any) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        return 50
    return min(max(valor, 1), 200)


def _en_utc(momento: Any) -> datetime | None:
    if not isinstance(momento, datetime):
        return None
    if momento.tzinfo is None:
        return momento.replace(tzinfo=UTC)
    return momento.astimezone(UTC)


def _momento_de(valor: Any) -> datetime | None:
    if isinstance(valor, datetime):
        return _en_utc(valor)
    if isinstance(valor, str) and valor:
        try:
            return _en_utc(datetime.fromisoformat(valor))
        except ValueError:
            return None
    return None


def _like(valor: str) -> str:
    escapado = valor.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escapado}%"


def _pasa_filtro(fila: Mapping[str, Any], criterios: Mapping[str, Any]) -> bool:
    contenido = _contenido_de(fila)
    usuario = criterios.get("usuario")
    if isinstance(usuario, str) and usuario and contenido.get("usuario") != usuario:
        return False
    agente = criterios.get("agente")
    if isinstance(agente, str) and agente:
        frase = str(contenido.get("agente") or "")
        if agente.casefold() not in frase.casefold():
            return False
    momento = _momento_de(contenido.get("fecha"))
    desde = _en_utc(criterios.get("desde"))
    hasta = _en_utc(criterios.get("hasta"))
    if desde is not None and (momento is None or momento < desde):
        return False
    return hasta is None or (momento is not None and momento <= hasta)


def _fila_leida(cruda: Mapping[str, Any]) -> dict[str, Any]:
    contenido = cruda["contenido"]
    if isinstance(contenido, str):
        contenido = json.loads(contenido)
    return {
        "id": cruda["id"],
        "contenido": contenido,
        "hash_anterior": cruda["hash_anterior"],
        "hash": cruda["hash"],
    }


def _pagina_cruda(crudas: Sequence[Mapping[str, Any]], limite: int) -> dict[str, Any]:
    hay_mas = len(crudas) > limite
    pagina = [_fila_leida(fila) for fila in crudas[:limite]]
    siguiente = pagina[-1]["id"] if hay_mas and pagina else None
    return {"filas": pagina, "siguiente_id": siguiente}


def _pagina(eventos: Sequence[Mapping[str, Any]], **criterios: Any) -> dict[str, Any]:
    limite = _limite(criterios.get("limite", 50))
    desde_id = criterios.get("desde_id")
    filtradas = [fila for fila in eventos if _pasa_filtro(fila, criterios)]
    ordenadas = sorted(filtradas, key=lambda fila: int(fila.get("id") or 0), reverse=True)
    if isinstance(desde_id, int):
        ordenadas = [fila for fila in ordenadas if int(fila.get("id") or 0) < desde_id]
    pagina = [copy.deepcopy(fila) for fila in ordenadas[:limite]]
    siguiente = pagina[-1]["id"] if len(ordenadas) > limite and pagina else None
    return {"filas": pagina, "siguiente_id": siguiente}


def _contenido_de(fila: Mapping[str, Any]) -> dict[str, Any]:
    crudo = fila.get("contenido")
    if isinstance(crudo, str):
        crudo = json.loads(crudo)
    if isinstance(crudo, Mapping):
        return dict(crudo)
    return {clave: valor for clave, valor in fila.items() if clave not in _FUERA_DEL_HASH}


def verificar_cadena(filas_cadena: Sequence[Mapping[str, Any]] | None = None) -> FilaRota | None:
    """``None`` si la cadena cierra. Si no, la primera fila rota."""
    if filas_cadena is None:
        filas_cadena = filas()
    anterior = HASH_INICIAL
    for indice, fila in enumerate(filas_cadena):
        hash_anterior = str(fila.get("hash_anterior") or "")
        identificador = fila.get("id")
        id_fila = identificador if isinstance(identificador, int) else None
        if hash_anterior != anterior:
            return FilaRota(indice=indice, id=id_fila, motivo="eslabon")
        contenido = _contenido_de(fila)
        if fila.get("hash") != calcular_hash(hash_anterior, contenido):
            return FilaRota(indice=indice, id=id_fila, motivo="hash")
        anterior = str(fila["hash"])
    return None


def exportar_jsonl(destino: Path | str) -> int:
    """Una línea JSON por fila. No envía nada al SIEM."""
    ruta = Path(destino)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    eventos = filas()
    with ruta.open("w", encoding="utf-8") as archivo:
        for fila in eventos:
            linea = {
                "id": fila.get("id"),
                "hash_anterior": fila["hash_anterior"],
                "hash": fila["hash"],
                "contenido": _contenido_de(fila),
            }
            archivo.write(json.dumps(linea, ensure_ascii=False, default=str) + "\n")
    return len(eventos)


def marcar_herramienta() -> Token[bool]:
    """La herramienta va a registrar la fila completa: ``check`` no duplica."""
    return _en_herramienta.set(True)


def soltar_herramienta(token: Token[bool]) -> None:
    _en_herramienta.reset(token)


def registrar_llamada(
    contexto: Any,
    herramienta: str,
    entrada: Any,
    salida: Any,
    decision: Any,
) -> None:
    """Registra una llamada de herramienta. Un fallo de la bitácora no la detiene.

    Si Postgres falla a mitad de la llamada, el evento no se copia a memoria:
    esa copia bifurcaría la cadena.
    """
    try:
        registrar(
            {
                "run_id": None if contexto is None else str(contexto.run_id),
                "usuario": None if contexto is None else contexto.user_id,
                "agente": None if contexto is None else contexto.agente,
                "actuando_por": None if contexto is None else contexto.actuando_por,
                "herramienta": herramienta,
                "entrada": entrada,
                "salida": salida,
                "decision": {
                    "permitida": decision.permitida,
                    "codigo": decision.codigo,
                    "mensaje": decision.mensaje,
                },
            }
        )
    except Exception:  # noqa: BLE001 - la bitácora no detiene la llamada
        return


def anotar_decision(evento: Any, entrada: Any | None = None) -> None:
    """Persiste un ``check`` que no pasó por ``herramienta_segura``.

    Dentro de la herramienta no escribe: el envoltorio guarda entrada y salida.
    """
    if _en_herramienta.get():
        return
    try:
        registrar(
            {
                "run_id": evento.run_id,
                "usuario": evento.user_id,
                "agente": evento.agente,
                "actuando_por": evento.actuando_por,
                "herramienta": evento.herramienta,
                "entrada": evento.argumentos if entrada is None else entrada,
                "salida": evento.mensaje,
                "decision": {
                    "permitida": evento.permitida,
                    "codigo": evento.codigo,
                    "mensaje": evento.mensaje,
                },
            }
        )
    except Exception:  # noqa: BLE001 - un check no falla si la bitácora no escribe
        return


def cli(argv: list[str]) -> int:
    """``verificar-auditoria``. 0 íntegra, 1 rota, 2 no se pudo leer."""
    if argv != ["verificar-auditoria"]:
        print(
            "uso: python -m basecards.plataforma verificar-auditoria",
            file=sys.stderr,
        )
        return 2
    from basecards.plataforma.config import obtener_settings

    if not usar_postgres(obtener_settings().app_db_url):
        print("auditoria: no se pudo leer la tabla", file=sys.stderr)
        return 2
    rota = verificar_cadena()
    if rota is None:
        print("auditoria: cadena íntegra")
        return 0
    print(
        f"auditoria: fila rota indice={rota.indice} id={rota.id} motivo={rota.motivo}",
        file=sys.stderr,
    )
    return 1


__all__ = [
    "HASH_INICIAL",
    "CadenaMemoria",
    "CadenaPostgres",
    "FilaRota",
    "anotar_decision",
    "backend_activo",
    "calcular_hash",
    "cli",
    "consultar",
    "contenido_canonico",
    "enmascarar",
    "exportar_jsonl",
    "filas",
    "frase_agente",
    "hash_contenido",
    "marcar_herramienta",
    "preparar_fila",
    "registrar",
    "registrar_enmascarador",
    "registrar_llamada",
    "reiniciar_auditoria",
    "resumir",
    "soltar_herramienta",
    "usar_backend",
    "usar_postgres",
    "verificar_cadena",
]
