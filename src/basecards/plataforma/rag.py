"""Memoria documental: chunks, BM25 y coseno fusionados con RRF (RP-04).

La tabla ``documentos_chunks`` vive en Postgres con pgvector (índice HNSW,
``EMBED_DIM=1024``). Cada chunk tiene área y versión. ``buscar`` solo devuelve
los de esa área o los marcados ``comun``. El área la pone el ``RunContext``;
no es un argumento del modelo.

Sin la tabla, la búsqueda usa un índice en memoria para que las pruebas no
necesiten la base. Indexar de verdad pide el servidor de embeddings del Tec
(``qwen3-embedding``) y la VPN. ``config/diccionario/`` no está en el repo:
si aparece, se indexa; si no, se omite.
"""

from __future__ import annotations

import hashlib
import re
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import numpy as np
import psycopg
import structlog
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from rank_bm25 import BM25Okapi

log = structlog.get_logger(__name__)

K_RRF = 60
K_MAX = 10
K_VECTOR = 50
EMBED_DIM = 1024
AREA_COMUN = "comun"
_TAMANO = 800
_SOLAPE = 100
_TOKEN = re.compile(r"[a-z0-9áéíóúñü]+", re.IGNORECASE)

RAIZ = Path(__file__).resolve().parents[3]
_FUENTES = (
    ("reglas", RAIZ / "config" / "reglas" / "base_cards.yaml", AREA_COMUN),
    ("politicas", RAIZ / "config" / "politica.yaml", AREA_COMUN),
    ("marca", RAIZ / "config" / "branding" / "banamex.yaml", AREA_COMUN),
)

_estado = threading.Lock()
_memoria: IndiceMemoria | None = None
_backend: Indice | None = None
_fallos_postgres: set[str] = set()
_motivo_postgres = "Postgres no responde o la tabla documentos_chunks no existe"


class IndexacionOmitida(Exception):
    """No hay tabla o no responde el servidor de embeddings. El comando sale 0."""


class RAGError(RuntimeError):
    """El índice no se escribió."""


@dataclass
class Fragmento:
    """Un trozo indexable. ``id`` es la clave que fusiona BM25 y coseno."""

    id: str
    documento_id: str
    version: str
    fuente: str
    area: str
    texto: str
    embedding: list[float] | None = None
    metadatos: dict[str, Any] = field(default_factory=dict)


class Indice(Protocol):
    def buscar(
        self,
        consulta: str,
        k: int,
        area: str,
        embedder: Any | None,
    ) -> list[dict[str, Any]]: ...

    def reemplazar(self, documento_id: str, fragmentos: list[Fragmento]) -> None: ...


def fusion_rrf(
    rankings: list[list[str]],
    k: int = K_RRF,
) -> list[tuple[str, float]]:
    """Suma ``1 / (k + puesto)``. A igual puntaje, gana el id menor.

    El puesto empieza en 1. Un id repetido en el mismo ranking solo cuenta
    la primera vez.
    """
    if k < 1:
        raise ValueError("k de RRF tiene que ser >= 1.")
    puntajes: dict[str, float] = {}
    for ranking in rankings:
        vistos: set[str] = set()
        puesto = 0
        for item in ranking:
            if item in vistos:
                continue
            vistos.add(item)
            puesto += 1
            puntajes[item] = puntajes.get(item, 0.0) + 1.0 / (k + puesto)
    return sorted(puntajes.items(), key=lambda par: (-par[1], par[0]))


def acotar_k(k: int) -> int:
    """``docs_buscar`` no devuelve más de 10 fragmentos."""
    return max(1, min(int(k), K_MAX))


def visible(area_chunk: str, area: str) -> bool:
    """El área propia y la etiqueta ``comun``. Otra área no se ve."""
    return area_chunk == AREA_COMUN or area_chunk == area


def trocear(texto: str, tamano: int = _TAMANO, solape: int = _SOLAPE) -> list[str]:
    """Corta el texto en ventanas. El paso siempre avanza."""
    limpio = texto.strip()
    if not limpio:
        return []
    if len(limpio) <= tamano:
        return [limpio]
    paso = max(1, tamano - solape)
    partes: list[str] = []
    inicio = 0
    while inicio < len(limpio):
        fin = min(inicio + tamano, len(limpio))
        partes.append(limpio[inicio:fin])
        if fin == len(limpio):
            break
        inicio += paso
    return partes


def _tokenizar(texto: str) -> list[str]:
    return [token.lower() for token in _TOKEN.findall(texto)]


def fuentes_a_indexar(raiz: Path | None = None) -> list[tuple[str, Path, str]]:
    """Reglas, políticas y marca. El diccionario entra solo si el directorio existe."""
    base = raiz or RAIZ
    if raiz is None:
        fijas = list(_FUENTES)
    else:
        fijas = [
            ("reglas", base / "config" / "reglas" / "base_cards.yaml", AREA_COMUN),
            ("politicas", base / "config" / "politica.yaml", AREA_COMUN),
            ("marca", base / "config" / "branding" / "banamex.yaml", AREA_COMUN),
        ]
    encontradas = [item for item in fijas if item[1].is_file()]
    diccionario = base / "config" / "diccionario"
    if not diccionario.is_dir():
        log.info("diccionario_ausente", ruta=str(diccionario))
        return encontradas
    for ruta in sorted(diccionario.rglob("*")):
        if ruta.is_file() and ruta.suffix.lower() in {".md", ".txt", ".yaml", ".yml"}:
            relativo = "diccionario/" + ruta.relative_to(diccionario).as_posix()
            encontradas.append((relativo, ruta, AREA_COMUN))
    return encontradas


def _version(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]


def fragmentos_de(documento_id: str, fuente: str, area: str, texto: str) -> list[Fragmento]:
    """Trocea un documento. La versión es el hash del texto completo."""
    version = _version(texto)
    return [
        Fragmento(
            id=f"{documento_id}:{indice}",
            documento_id=documento_id,
            version=version,
            fuente=fuente,
            area=area,
            texto=parte,
            metadatos={"indice": indice},
        )
        for indice, parte in enumerate(trocear(texto))
    ]


def _ranking_bm25(consulta: str, fragmentos: list[Fragmento]) -> list[str]:
    if not fragmentos:
        return []
    corpus = [_tokenizar(item.texto) or ["vacio"] for item in fragmentos]
    puntajes = BM25Okapi(corpus).get_scores(_tokenizar(consulta))
    orden = sorted(
        range(len(fragmentos)),
        key=lambda i: (-float(puntajes[i]), fragmentos[i].id),
    )
    return [fragmentos[i].id for i in orden]


def _ranking_coseno(vector: list[float], fragmentos: list[Fragmento]) -> list[str]:
    consulta = np.asarray(vector, dtype=float)
    norma_q = float(np.linalg.norm(consulta))
    pares: list[tuple[float, str]] = []
    for item in fragmentos:
        if not item.embedding:
            continue
        actual = np.asarray(item.embedding, dtype=float)
        norma = float(np.linalg.norm(actual))
        similitud = (
            0.0
            if norma_q == 0 or norma == 0
            else float(np.dot(consulta, actual) / (norma_q * norma))
        )
        pares.append((similitud, item.id))
    pares.sort(key=lambda par: (-par[0], par[1]))
    return [identificador for _, identificador in pares]


def _salida(
    fragmentos: list[Fragmento], fusion: list[tuple[str, float]], k: int
) -> list[dict[str, Any]]:
    por_id = {item.id: item for item in fragmentos}
    salida: list[dict[str, Any]] = []
    for identificador, puntaje in fusion[:k]:
        item = por_id.get(identificador)
        if item is None:
            continue
        salida.append(
            {
                "fuente": item.fuente,
                "texto": item.texto,
                "documento_id": item.documento_id,
                "version": item.version,
                "area": item.area,
                "puntaje": puntaje,
            }
        )
    return salida


class IndiceMemoria:
    """BM25 y, si hay vectores, coseno. Lo usan las pruebas y el respaldo sin tabla."""

    def __init__(self) -> None:
        self._chunks: list[Fragmento] = []
        self._lock = threading.Lock()

    def reemplazar(self, documento_id: str, fragmentos: list[Fragmento]) -> None:
        with self._lock:
            self._chunks = [item for item in self._chunks if item.documento_id != documento_id]
            self._chunks.extend(fragmentos)

    def vaciar(self) -> None:
        with self._lock:
            self._chunks = []

    def buscar(
        self,
        consulta: str,
        k: int,
        area: str,
        embedder: Any | None,
    ) -> list[dict[str, Any]]:
        with self._lock:
            candidatos = [item for item in self._chunks if visible(item.area, area)]
        if not candidatos or not consulta.strip():
            return []
        rankings = [_ranking_bm25(consulta, candidatos)]
        vector = _vector_de(consulta, embedder)
        if vector is not None and any(item.embedding for item in candidatos):
            rankings.append(_ranking_coseno(vector, candidatos))
        return _salida(candidatos, fusion_rrf(rankings), acotar_k(k))


def _url_libpq(url: str) -> str:
    """Quita el dialecto de SQLAlchemy. psycopg solo entiende ``postgresql://``."""
    for origen in ("postgresql+psycopg://", "postgres+psycopg://"):
        if url.startswith(origen):
            return "postgresql://" + url[len(origen) :]
    return url


def _vector_de(consulta: str, embedder: Any | None) -> list[float] | None:
    if embedder is None:
        return None
    try:
        vector = embedder(consulta)
    except Exception as exc:  # noqa: BLE001 - sin embeddings queda solo BM25
        log.warning("embeddings_no_disponibles", error=type(exc).__name__)
        return None
    if not isinstance(vector, list) or not vector:
        return None
    return [float(valor) for valor in vector]


class IndicePostgres:
    """Coseno con ``<=>`` (HNSW) y BM25 sobre los textos del área permitida."""

    def __init__(self, url: str) -> None:
        self.url = url

    def _conectar(self) -> psycopg.Connection:
        from pgvector.psycopg import register_vector

        conn = psycopg.connect(self.url, connect_timeout=2, row_factory=dict_row)
        register_vector(conn)
        return conn

    def comprobar(self) -> None:
        try:
            with self._conectar() as conn:
                conn.execute("SELECT 1 FROM documentos_chunks LIMIT 0")
        except psycopg.errors.UndefinedTable as exc:
            raise IndexacionOmitida(
                "La tabla documentos_chunks no existe. Aplica infra/postgres/init.sql "
                "como bc_admin o recrea el volumen."
            ) from exc
        except psycopg.Error as exc:
            raise IndexacionOmitida("Postgres no responde.") from exc

    def reemplazar(self, documento_id: str, fragmentos: list[Fragmento]) -> None:
        for item in fragmentos:
            if item.embedding is None or len(item.embedding) != EMBED_DIM:
                medida = 0 if item.embedding is None else len(item.embedding)
                raise RAGError(
                    f"El embedding de {item.id} mide {medida}; la columna es vector({EMBED_DIM})."
                )
        with self._conectar() as conn:
            conn.execute(
                "DELETE FROM documentos_chunks WHERE documento_id = %s",
                (documento_id,),
            )
            for item in fragmentos:
                conn.execute(
                    """
                    INSERT INTO documentos_chunks
                        (documento_id, version, fuente, area, texto, embedding, metadatos)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        item.documento_id,
                        item.version,
                        item.fuente,
                        item.area,
                        item.texto,
                        item.embedding,
                        Jsonb(item.metadatos),
                    ),
                )

    def buscar(
        self,
        consulta: str,
        k: int,
        area: str,
        embedder: Any | None,
    ) -> list[dict[str, Any]]:
        if not consulta.strip():
            return []
        with self._conectar() as conn:
            filas = conn.execute(
                """
                SELECT id::text AS id, documento_id, version, fuente, area, texto, embedding
                FROM documentos_chunks
                WHERE area = %s OR area = %s
                """,
                (area, AREA_COMUN),
            ).fetchall()
            ranking_vector: list[str] = []
            vector = _vector_de(consulta, embedder)
            if vector is not None and len(vector) == EMBED_DIM:
                crudas = conn.execute(
                    """
                    SELECT id::text AS id
                    FROM documentos_chunks
                    WHERE (area = %s OR area = %s) AND embedding IS NOT NULL
                    ORDER BY embedding <=> %s
                    LIMIT %s
                    """,
                    (area, AREA_COMUN, vector, K_VECTOR),
                ).fetchall()
                ranking_vector = [str(fila["id"]) for fila in crudas]
        fragmentos = [
            Fragmento(
                id=str(fila["id"]),
                documento_id=str(fila["documento_id"]),
                version=str(fila["version"]),
                fuente=str(fila["fuente"]),
                area=str(fila["area"]),
                texto=str(fila["texto"]),
                embedding=list(fila["embedding"]) if fila["embedding"] is not None else None,
            )
            for fila in filas
        ]
        if not fragmentos:
            return []
        rankings = [_ranking_bm25(consulta, fragmentos)]
        if ranking_vector:
            rankings.append(ranking_vector)
        return _salida(fragmentos, fusion_rrf(rankings), acotar_k(k))


def _indice_memoria() -> IndiceMemoria:
    global _memoria
    if _memoria is None:
        _memoria = IndiceMemoria()
    return _memoria


def backend_activo() -> Indice:
    """Postgres si ``usar_postgres`` lo dejó; si no, la memoria."""
    return _backend if _backend is not None else _indice_memoria()


def usar_backend(indice: Indice | None) -> None:
    """``None`` vuelve al índice en memoria."""
    global _backend
    with _estado:
        _backend = indice


def motivo_postgres() -> str:
    """Por qué la última conexión no dejó la tabla activa."""
    return _motivo_postgres


def usar_postgres(url: str, *, reintentar: bool = False) -> bool:
    """Activa la tabla si existe. Si no, la búsqueda sigue en memoria.

    No imprime la URL: puede traer la contraseña. Un fallo queda recordado
    para no volver a esperar la conexión en cada llamada.
    """
    global _motivo_postgres
    if not url:
        _motivo_postgres = "No hay APP_DB_URL."
        return False
    if not reintentar and url in _fallos_postgres:
        return False
    try:
        indice = IndicePostgres(_url_libpq(url))
        indice.comprobar()
    except IndexacionOmitida as exc:
        _motivo_postgres = str(exc)
        _fallos_postgres.add(url)
        return False
    except Exception as exc:  # noqa: BLE001 - sin red se queda en memoria
        _motivo_postgres = "Postgres no responde."
        log.warning("rag_sin_postgres", error=type(exc).__name__)
        _fallos_postgres.add(url)
        return False
    usar_backend(indice)
    _fallos_postgres.discard(url)
    _motivo_postgres = ""
    return True


def reiniciar_rag() -> None:
    """Vacía la memoria y olvida Postgres. Lo usan las pruebas."""
    global _memoria, _backend, _motivo_postgres
    with _estado:
        _memoria = IndiceMemoria()
        _backend = None
        _motivo_postgres = "Postgres no responde o la tabla documentos_chunks no existe"
        _fallos_postgres.clear()


def buscar(
    consulta: str,
    k: int = 5,
    area: str = "",
    *,
    indice: Indice | None = None,
    embedder: Any | None = None,
) -> list[dict[str, Any]]:
    """Hasta ``k`` fragmentos (nunca más de 10) con fuente, del área o ``comun``."""
    if not area or not consulta.strip():
        return []
    destino = indice if indice is not None else backend_activo()
    return destino.buscar(consulta, acotar_k(k), area, embedder)


def _embedder_ollama(settings: Any) -> Any:
    from basecards.plataforma.llm import crear_embeddings

    modelo = crear_embeddings(settings)
    if int(settings.embed_dim) != EMBED_DIM:
        raise RAGError(f"EMBED_DIM={settings.embed_dim} y la columna es vector({EMBED_DIM}).")

    def embedir_uno(texto: str) -> list[float]:
        return [float(valor) for valor in modelo.embed_query(texto)]

    def embedir_lote(textos: list[str]) -> list[list[float]]:
        vectores = modelo.embed_documents(textos)
        return [[float(valor) for valor in vector] for vector in vectores]

    embedir_uno.lote = embedir_lote  # type: ignore[attr-defined]
    return embedir_uno


def indexar(
    *,
    settings: Any | None = None,
    embedder: Any | None = None,
    indice: Indice | None = None,
    raiz: Path | None = None,
) -> int:
    """Indexa las fuentes que existen. Sin tabla o sin embeddings, no escribe.

    ``indice`` (memoria) no llama al servidor: sirve para probar el corte.
    En Postgres cada vector tiene que medir 1024 o no se inserta.
    """
    from basecards.plataforma.config import obtener_settings

    settings = settings or obtener_settings()
    grupos: dict[str, list[Fragmento]] = {}
    for documento_id, ruta, area in fuentes_a_indexar(raiz):
        texto = ruta.read_text(encoding="utf-8")
        fuente = ruta.relative_to(raiz or RAIZ).as_posix()
        grupos[documento_id] = fragmentos_de(documento_id, fuente, area, texto)
    if indice is not None:
        for documento_id, fragmentos in grupos.items():
            indice.reemplazar(documento_id, fragmentos)
        return sum(len(grupo) for grupo in grupos.values())

    if not usar_postgres(settings.app_db_url, reintentar=True):
        raise IndexacionOmitida(motivo_postgres())
    destino = backend_activo()
    if embedder is None:
        try:
            embedder = _embedder_ollama(settings)
            muestra = embedder("ok")
        except RAGError:
            raise
        except Exception as exc:
            raise IndexacionOmitida(
                "El servidor de embeddings no responde. Hace falta la VPN del Tec "
                "y qwen3-embedding en ese servidor."
            ) from exc
        if len(muestra) != EMBED_DIM:
            raise RAGError(f"El embedding mide {len(muestra)}; se esperaba {EMBED_DIM}.")
    lote = getattr(embedder, "lote", None)
    for documento_id, fragmentos in grupos.items():
        textos = [item.texto for item in fragmentos]
        if lote is not None:
            vectores = lote(textos)
        else:
            vectores = [embedder(texto) for texto in textos]
        if len(vectores) != len(fragmentos):
            raise RAGError(f"Embeddings de {documento_id}: llegaron {len(vectores)}.")
        for item, vector in zip(fragmentos, vectores, strict=True):
            if len(vector) != EMBED_DIM:
                raise RAGError(
                    f"El embedding de {item.id} mide {len(vector)}; se esperaba {EMBED_DIM}."
                )
            item.embedding = vector
        destino.reemplazar(documento_id, fragmentos)
    return sum(len(grupo) for grupo in grupos.values())


def main(argv: list[str] | None = None) -> int:
    """``python -m basecards.plataforma.rag``. Sale 0 si no hay tabla o embeddings."""
    del argv
    try:
        cantidad = indexar()
    except IndexacionOmitida as exc:
        print(f"indexar-docs: {exc}")
        return 0
    except Exception as exc:  # noqa: BLE001 - un fallo de escritura no se disfraza de omisión
        print(f"indexar-docs: error de escritura: {exc}", file=sys.stderr)
        return 1
    print(f"indexar-docs: {cantidad} fragmentos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
