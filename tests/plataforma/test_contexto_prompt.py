"""Ensamblado de contexto sin base (Manual §4.5).

Sistema, preferencias, resumen, últimos mensajes, evidencia y RAG, en ese
orden y con los topes del manual.
"""

from __future__ import annotations

from basecards.plataforma.contexto_prompt import (
    MAX_FRAGMENTOS_RAG,
    MAX_MENSAJES,
    MAX_TOKENS_PREFERENCIAS,
    ensamblar_contexto,
    estimar_tokens,
)


def test_partes_siguen_el_orden_del_manual() -> None:
    ctx = ensamblar_contexto(
        sistema="sistema",
        preferencias="prefiere tablas",
        resumen_hilo="resumen del hilo",
        mensajes=["m1", "m2"],
        evidencia=["ev1"],
        fragmentos_rag=["f1", "f2"],
    )
    assert ctx.partes() == (
        "sistema",
        "prefiere tablas",
        "resumen del hilo",
        "m1\nm2",
        "ev1",
        "f1\nf2",
    )


def test_omite_los_bloques_vacios_sin_cambiar_el_orden() -> None:
    ctx = ensamblar_contexto(sistema="sistema", mensajes=["solo"])
    assert ctx.partes() == ("sistema", "solo")
    assert ctx.preferencias == ""
    assert ctx.resumen_hilo == ""
    assert ctx.evidencia == ()
    assert ctx.fragmentos_rag == ()


def test_preferencias_no_pasan_de_300_tokens() -> None:
    justo = "b" * (MAX_TOKENS_PREFERENCIAS * 4)
    de_sobra = "a" * (MAX_TOKENS_PREFERENCIAS * 4 + 4)
    assert estimar_tokens(justo) == MAX_TOKENS_PREFERENCIAS
    assert estimar_tokens(de_sobra) == MAX_TOKENS_PREFERENCIAS + 1

    cabe = ensamblar_contexto(sistema="s", preferencias=justo)
    recortado = ensamblar_contexto(sistema="s", preferencias=de_sobra)
    assert cabe.preferencias == justo
    assert len(recortado.preferencias) == MAX_TOKENS_PREFERENCIAS * 4
    assert estimar_tokens(recortado.preferencias) <= MAX_TOKENS_PREFERENCIAS


def test_preferencias_desde_un_mapa() -> None:
    ctx = ensamblar_contexto(
        sistema="s",
        preferencias={"detalle": "alto", "cifras": "miles"},
    )
    assert ctx.preferencias == "detalle: alto\ncifras: miles"
    assert ctx.partes() == ("s", "detalle: alto\ncifras: miles")


def test_solo_los_ultimos_seis_mensajes() -> None:
    mensajes = [f"m{i}" for i in range(8)]
    ctx = ensamblar_contexto(sistema="s", mensajes=mensajes)
    assert ctx.mensajes == tuple(mensajes[-MAX_MENSAJES:])
    assert ctx.mensajes[0] == "m2"
    assert ctx.mensajes[-1] == "m7"


def test_a_lo_mas_cinco_fragmentos_rag() -> None:
    fragmentos = [f"f{i}" for i in range(7)]
    ctx = ensamblar_contexto(sistema="s", fragmentos_rag=fragmentos)
    assert ctx.fragmentos_rag == tuple(fragmentos[:MAX_FRAGMENTOS_RAG])
    assert ctx.fragmentos_rag[0] == "f0"
    assert "f5" not in ctx.fragmentos_rag


def test_la_evidencia_no_tiene_tope_de_fragmentos() -> None:
    evidencia = [f"e{i}" for i in range(9)]
    ctx = ensamblar_contexto(sistema="s", evidencia=evidencia)
    assert ctx.evidencia == tuple(evidencia)
