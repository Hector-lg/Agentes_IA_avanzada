"""RAG: RRF, RBAC por área y las herramientas docs_buscar / reglas_explicar.

Lo que no necesita Postgres corre siempre. Lo marcado con ``integracion``
se salta si no hay ``APP_DB_URL`` o si la tabla ``documentos_chunks`` no existe.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from basecards.copiloto.herramientas import HERRAMIENTAS_COPILOTO
from basecards.copiloto.herramientas.docs import explicar_regla, herramientas_docs
from basecards.plataforma.auditoria import reiniciar_auditoria
from basecards.plataforma.config import Settings
from basecards.plataforma.contexto import RunContext
from basecards.plataforma.loop_react import config_loop
from basecards.plataforma.policy import reiniciar_politica
from basecards.plataforma.rag import (
    EMBED_DIM,
    K_RRF,
    Fragmento,
    IndexacionOmitida,
    IndiceMemoria,
    RAGError,
    acotar_k,
    backend_activo,
    buscar,
    fragmentos_de,
    fuentes_a_indexar,
    fusion_rrf,
    indexar,
    main,
    motivo_postgres,
    reiniciar_rag,
    trocear,
    usar_backend,
    usar_postgres,
)


@pytest.fixture(autouse=True)
def _indice_vacio() -> None:
    reiniciar_rag()
    reiniciar_auditoria()
    reiniciar_politica()
    yield
    reiniciar_rag()
    reiniciar_auditoria()
    reiniciar_politica()


def _settings() -> Settings:
    return Settings(_env_file=None, perfil="S")


def _contexto(area: str = "riesgo") -> RunContext:
    return RunContext(
        run_id=UUID("00000000-0000-0000-0000-000000000014"),
        user_id="analista-1",
        roles=["analista"],
        area=area,
        session_id=UUID("00000000-0000-0000-0000-000000000015"),
        agente="copiloto",
        actuando_por="svc-agente-copiloto",
    )


def _fragmento(
    identificador: str,
    texto: str,
    *,
    area: str,
    fuente: str,
    embedding: list[float] | None = None,
    documento: str | None = None,
) -> Fragmento:
    return Fragmento(
        id=identificador,
        documento_id=documento or identificador,
        version="v1",
        fuente=fuente,
        area=area,
        texto=texto,
        embedding=embedding,
    )


def test_rrf_combina_rankings() -> None:
    fusion = fusion_rrf([["a", "b", "c"], ["b", "c", "a"]], k=K_RRF)
    assert [item for item, _ in fusion] == ["b", "a", "c"]
    assert fusion[0][1] == pytest.approx(1 / 62 + 1 / 61)


def test_rrf_empata_por_id() -> None:
    fusion = fusion_rrf([["m"], ["z"]], k=60)
    assert [item for item, _ in fusion] == ["m", "z"]
    assert fusion[0][1] == fusion[1][1] == pytest.approx(1 / 61)


def test_rrf_ignora_un_id_repetido_en_el_mismo_ranking() -> None:
    fusion = fusion_rrf([["a", "a", "b"]], k=60)
    assert [item for item, _ in fusion] == ["a", "b"]
    assert fusion[0][1] == pytest.approx(1 / 61)
    assert fusion[1][1] == pytest.approx(1 / 62)


def test_k_no_pasa_de_diez() -> None:
    assert acotar_k(50) == 10
    assert acotar_k(0) == 1
    indice = IndiceMemoria()
    indice.reemplazar(
        "lote",
        [
            _fragmento(f"c{n}", f"alpha termino {n}", area="riesgo", fuente=f"f{n}.txt")
            for n in range(12)
        ],
    )
    assert len(buscar("alpha", k=50, area="riesgo", indice=indice)) == 10


def test_rbac_oculta_otra_area_y_devuelve_fuente() -> None:
    indice = IndiceMemoria()
    indice.reemplazar(
        "reglas",
        [
            _fragmento(
                "r1",
                "mora vintage del area",
                area="riesgo",
                fuente="config/reglas/base_cards.yaml",
                embedding=[1.0, 0.0],
            )
        ],
    )
    indice.reemplazar(
        "secreto",
        [
            _fragmento(
                "s1",
                "mora vintage secreto",
                area="cobranza",
                fuente="secreto.yaml",
                embedding=[1.0, 0.0],
            )
        ],
    )
    indice.reemplazar(
        "marca",
        [
            _fragmento(
                "m1",
                "manual de marca banamex",
                area="comun",
                fuente="config/branding/banamex.yaml",
                embedding=[0.0, 1.0],
            )
        ],
    )

    def embedder(consulta: str) -> list[float]:
        return [1.0, 0.0] if "mora" in consulta else [0.0, 1.0]

    vistos = buscar("mora vintage", k=10, area="riesgo", indice=indice, embedder=embedder)
    fuentes = {item["fuente"] for item in vistos}
    assert "secreto.yaml" not in fuentes
    assert "config/reglas/base_cards.yaml" in fuentes
    assert all(item["fuente"] for item in vistos)
    assert all(item["area"] in {"riesgo", "comun"} for item in vistos)
    assert len(vistos) <= 10


def test_diccionario_ausente_no_rompe() -> None:
    ids = [documento for documento, _, _ in fuentes_a_indexar()]
    assert "reglas" in ids
    assert "politicas" in ids
    assert "marca" in ids
    assert not any(documento.startswith("diccionario/") for documento in ids)


def test_trocear_avanza() -> None:
    partes = trocear("a" * 2000, tamano=800, solape=100)
    assert len(partes) > 1
    assert all(len(parte) <= 800 for parte in partes)
    assert fragmentos_de("reglas", "config/reglas/base_cards.yaml", "comun", "hola")[
        0
    ].fuente.endswith("base_cards.yaml")


def test_indexar_en_memoria_no_pide_embeddings(tmp_path: Path) -> None:
    reglas = tmp_path / "config" / "reglas"
    reglas.mkdir(parents=True)
    (reglas / "base_cards.yaml").write_text("severidades:\n  R-01: critica\n", encoding="utf-8")
    indice = IndiceMemoria()
    cantidad = indexar(indice=indice, raiz=tmp_path)
    assert cantidad >= 1
    vistos = buscar("critica", k=5, area="riesgo", indice=indice)
    assert vistos
    assert vistos[0]["fuente"].endswith("base_cards.yaml")
    assert vistos[0]["area"] == "comun"


def test_cli_omite_sin_tabla(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fallar(**kwargs: object) -> int:
        del kwargs
        raise IndexacionOmitida("sin tabla")

    monkeypatch.setattr("basecards.plataforma.rag.indexar", fallar)
    assert main([]) == 0
    assert "sin tabla" in capsys.readouterr().out


def test_cli_avisa_error_de_escritura(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fallar(**kwargs: object) -> int:
        del kwargs
        raise RAGError("dimension")

    monkeypatch.setattr("basecards.plataforma.rag.indexar", fallar)
    assert main([]) == 1
    assert "dimension" in capsys.readouterr().err


def test_docs_buscar_respeta_area_y_no_pide_el_area() -> None:
    indice = IndiceMemoria()
    indice.reemplazar(
        "reglas",
        [_fragmento("r1", "mora vintage visible", area="riesgo", fuente="reglas.yaml")],
    )
    indice.reemplazar(
        "secreto",
        [_fragmento("s1", "mora vintage secreto", area="cobranza", fuente="secreto.yaml")],
    )
    usar_backend(indice)
    herramientas = {herramienta.name: herramienta for herramienta in herramientas_docs()}
    assert "area" not in herramientas["docs_buscar"].args_schema.model_fields
    assert "area" not in herramientas["reglas_explicar"].args_schema.model_fields
    config = config_loop(_settings(), contexto=_contexto("riesgo"))
    texto = herramientas["docs_buscar"].invoke({"consulta": "mora vintage", "k": 5}, config=config)
    datos = json.loads(texto)
    assert len(datos["fragmentos"]) <= 10
    assert datos["fragmentos"]
    assert all(item["fuente"] for item in datos["fragmentos"])
    assert "secreto.yaml" not in texto
    negado = herramientas["docs_buscar"].invoke({"consulta": "mora", "k": 11}, config=config)
    assert "10" in negado


def test_reglas_explicar_lee_el_catalogo() -> None:
    assert explicar_regla("R-01")["severidad"] == "critica"
    assert explicar_regla("R-01")["encontrada"] is True
    assert explicar_regla("R-01")["critica_de_esquema"] is True
    assert "enraccts_min" in explicar_regla("K-01")["umbrales"]
    assert explicar_regla("NO-EXISTE")["encontrada"] is False
    config = config_loop(_settings(), contexto=_contexto())
    herramienta = {item.name: item for item in herramientas_docs()}["reglas_explicar"]
    datos = json.loads(herramienta.invoke({"regla_id": "R-01"}, config=config))
    assert datos["severidad"] == "critica"
    assert datos["llamada_id"].startswith("ll-")


def test_el_grafo_sigue_con_ocho_herramientas() -> None:
    assert "docs_buscar" not in HERRAMIENTAS_COPILOTO
    assert "reglas_explicar" not in HERRAMIENTAS_COPILOTO
    assert len(HERRAMIENTAS_COPILOTO) == 8


@pytest.mark.integracion
def test_postgres_filtra_por_area() -> None:
    url = os.environ.get("APP_DB_URL", "").strip()
    if not url or not usar_postgres(url, reintentar=True):
        pytest.skip(motivo_postgres() or "sin APP_DB_URL")
    indice = backend_activo()
    vector = [0.0] * EMBED_DIM
    vector[0] = 1.0
    propio = f"test-14-{uuid4().hex}"
    ajeno = f"test-14-{uuid4().hex}"
    try:
        indice.reemplazar(
            propio,
            [
                _fragmento(
                    "no-se-usa",
                    "mora de prueba del area",
                    area="riesgo",
                    fuente="prueba.yaml",
                    embedding=vector,
                    documento=propio,
                )
            ],
        )
        indice.reemplazar(
            ajeno,
            [
                _fragmento(
                    "tampoco",
                    "mora secreta de otra area",
                    area="cobranza",
                    fuente="secreto.yaml",
                    embedding=vector,
                    documento=ajeno,
                )
            ],
        )
        vistos = buscar(
            "mora de prueba",
            k=10,
            area="riesgo",
            embedder=lambda _consulta: vector,
        )
    finally:
        indice.reemplazar(propio, [])
        indice.reemplazar(ajeno, [])
    fuentes = {item["fuente"] for item in vistos}
    assert "prueba.yaml" in fuentes
    assert "secreto.yaml" not in fuentes
    assert all(item["area"] in {"riesgo", "comun"} for item in vistos)
