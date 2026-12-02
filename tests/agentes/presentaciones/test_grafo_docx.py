"""El grafo elige el ensamblador por formato: .docx usa el reporte Word; .pptx no cambia."""

from __future__ import annotations

from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from basecards.agentes.presentaciones.grafo import PresentacionesDependencies, construir_grafo
from tests.agentes.presentaciones.test_grafo import _config, _dependencias, _entrada


def _con_reporte(tmp_path: Path, llamadas: list[str]) -> PresentacionesDependencies:
    deps = _dependencias(tmp_path)
    original = deps.pptx_ensamblar

    def pptx(*args, **kwargs):
        llamadas.append("pptx")
        return original(*args, **kwargs)

    def docx(_skill, salida, **_kwargs):
        llamadas.append("docx")
        Path(salida).parent.mkdir(parents=True, exist_ok=True)
        Path(salida).write_bytes(b"docx-falso")
        return Path(salida)

    return PresentacionesDependencies(
        **{**deps.__dict__, "pptx_ensamblar": pptx, "reporte_docx_ensamblar": docx}
    )


def test_borrador_docx_usa_el_reporte_word(tmp_path: Path) -> None:
    llamadas: list[str] = []
    grafo = construir_grafo(_con_reporte(tmp_path, llamadas), checkpointer=InMemorySaver())
    entrada = {**_entrada(tmp_path), "ruta_pptx": str(tmp_path / "borrador.docx")}

    pausa = grafo.invoke(entrada, config=_config("analista", thread_id="h-docx"))

    assert llamadas == ["docx"]
    assert pausa["__interrupt__"][0].value["ruta"].endswith("borrador.docx")


def test_borrador_pptx_sigue_igual(tmp_path: Path) -> None:
    llamadas: list[str] = []
    grafo = construir_grafo(_con_reporte(tmp_path, llamadas), checkpointer=InMemorySaver())

    grafo.invoke(_entrada(tmp_path), config=_config("analista", thread_id="h-pptx"))

    assert llamadas == ["pptx"]


def test_docx_sin_ensamblador_termina_en_error(tmp_path: Path) -> None:
    grafo = construir_grafo(_dependencias(tmp_path), checkpointer=InMemorySaver())
    entrada = {**_entrada(tmp_path), "ruta_pptx": str(tmp_path / "borrador.docx")}

    resultado = grafo.invoke(entrada, config=_config("analista", thread_id="h-sin"))

    assert resultado["error"]["origen"] == "ensamblar_pptx"
    assert "__interrupt__" not in resultado


def test_la_portada_dice_quien_presenta(tmp_path: Path) -> None:
    capturado: dict = {}
    deps = _dependencias(tmp_path)
    original = deps.pptx_ensamblar

    def pptx(*args, **kwargs):
        capturado.update(kwargs["contenido"])
        return original(*args, **kwargs)

    deps = PresentacionesDependencies(**{**deps.__dict__, "pptx_ensamblar": pptx})
    grafo = construir_grafo(deps, checkpointer=InMemorySaver())
    entrada = {**_entrada(tmp_path), "corte": "202609", "presentado_por": "Ana Analista"}

    grafo.invoke(entrada, config=_config("analista", thread_id="h-presenta"))

    assert capturado["portada"]["subtitulo"] == "Corte 202609 · Presenta: Ana Analista"
    assert "conclusiones_y_consideraciones" in capturado


def test_secciones_de_texto_entre_graficas() -> None:
    from basecards.herramientas.pptx_ensamblar import leer_secciones_skill
    from tests.agentes.presentaciones.test_grafo import SKILL

    tipos = {s.clave: s.tipo for s in leer_secciones_skill(SKILL)}
    assert tipos["conclusiones_y_consideraciones"] == "texto"
    assert tipos["siguientes_pasos"] == "cierre"
