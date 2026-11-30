"""Pruebas puras de los guardrails del loop ReAct (sin grafo ni LLM)."""

from __future__ import annotations

import pytest

from basecards.plataforma.guardrails import (
    clave_llamada,
    excede_presupuesto,
    excede_tope,
    historial_no_cabe,
    recortar_resultado,
)


def test_clave_llamada_ignora_el_orden_de_las_claves() -> None:
    assert clave_llamada("buscar", {"b": 1, "a": 2}) == clave_llamada("buscar", {"a": 2, "b": 1})
    anidada = clave_llamada("buscar", {"z": {"b": 1, "a": 2}})
    assert anidada == clave_llamada("buscar", {"z": {"a": 2, "b": 1}})


def test_clave_llamada_distingue_herramienta_y_valores() -> None:
    assert clave_llamada("buscar", {"q": "a"}) != clave_llamada("otra", {"q": "a"})
    assert clave_llamada("buscar", {"q": "a"}) != clave_llamada("buscar", {"q": "b"})
    assert clave_llamada("buscar", None) == clave_llamada("buscar", {})


@pytest.mark.parametrize(
    ("pasos", "tope", "esperado"),
    [(7, 8, False), (8, 8, True), (9, 8, True)],
)
def test_excede_tope(pasos: int, tope: int, esperado: bool) -> None:
    assert excede_tope(pasos, tope) is esperado


@pytest.mark.parametrize(
    ("tokens", "esperado"),
    [(80, False), (81, True), (0, False)],
)
def test_excede_presupuesto_es_estricto(tokens: int, esperado: bool) -> None:
    assert excede_presupuesto(tokens, 100, 0.8) is esperado


def test_excede_presupuesto_sin_ventana_no_dispara() -> None:
    assert excede_presupuesto(10_000, 0, 0.8) is False


@pytest.mark.parametrize(
    ("largo", "esperado"),
    [(400, False), (404, True)],
)
def test_historial_no_cabe(largo: int, esperado: bool) -> None:
    assert historial_no_cabe("x" * largo, 100) is esperado


def test_historial_vacio_cabe() -> None:
    assert historial_no_cabe("", 100) is False


def test_recortar_resultado_conserva_textos_cortos() -> None:
    assert recortar_resultado("ok", limite=10) == "ok"
    assert recortar_resultado("abcdefghijklmnopqrstuvwxyz", limite=10) == "abcdefg..."
    assert len(recortar_resultado("abcdefghijklmnopqrstuvwxyz", limite=10)) == 10
