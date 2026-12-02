from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from basecards.presentaciones.nodos.redactar import RedaccionError, redactar_seccion


@dataclass
class Respuesta:
    content: str


class LLMFalso:
    def __init__(self, respuestas: list[str]) -> None:
        self.respuestas = iter(respuestas)
        self.llamadas: list[dict] = []

    def invoke(self, messages, **kwargs):
        self.llamadas.append({"messages": messages, **kwargs})
        return Respuesta(next(self.respuestas))


def test_redactar_reintenta_cifras_y_envia_num_ctx() -> None:
    llm = LLMFalso(
        [
            "La tasa observada es 2.34%.",
            "La tasa observada es {{m.tasa_ncl.202401.MOB12|pct2}}.",
        ]
    )

    texto = redactar_seccion(
        "Explicar NCL.",
        {"{{m.tasa_ncl.202401.MOB12|pct2}}": 0.0234},
        llm=llm,
        num_ctx=32768,
    )

    assert "{{m.tasa_ncl.202401.MOB12|pct2}}" in texto
    assert len(llm.llamadas) == 2
    assert all(llamada["options"]["num_ctx"] == 32768 for llamada in llm.llamadas)
    assert all(llamada["reasoning"] is False for llamada in llm.llamadas)


def test_redactar_emite_e_red_002_al_segundo_fallo() -> None:
    llm = LLMFalso(["La tasa es 2.34%.", "El saldo es $1,000."])

    with pytest.raises(RedaccionError, match="E-RED-002"):
        redactar_seccion("Explicar el hallazgo.", {}, llm=llm, num_ctx=16384)

    assert len(llm.llamadas) == 2


@pytest.mark.parametrize(
    "texto",
    [
        "La cosecha de enero 2024 eleva su Over 30.",
        "La cosecha 202401 (2024-01) con DARIA 2.0 sigue en deterioro.",
    ],
)
def test_redactar_admite_fechas_y_nombres_de_catalogo(texto: str) -> None:
    llm = LLMFalso([texto])
    assert redactar_seccion(
        "Título.", {}, llm=llm, num_ctx=16384, forma="titulo", etiquetas=["DARIA 2.0"]
    )


def test_redactar_rechaza_informes_largos_y_marcadores_inventados() -> None:
    largo = " ".join(["palabra"] * 40)
    inventado = "Sube a {{m.tasa_ncl.202401.MOB99|pct2}}."
    with pytest.raises(RedaccionError, match="E-RED-002"):
        redactar_seccion(
            "Título.", {}, llm=LLMFalso([largo, inventado]), num_ctx=16384, forma="titulo"
        )


def test_redactar_limpia_markdown_y_deja_una_vineta_por_linea() -> None:
    llm = LLMFalso(["- **Primera** idea\n2. Segunda idea\n\n• Tercera idea"])
    texto = redactar_seccion("Resumen.", {}, llm=llm, num_ctx=16384, forma="vinetas")
    assert texto.splitlines() == ["Primera idea", "Segunda idea", "Tercera idea"]


def test_el_reintento_recibe_las_cifras_que_fallaron() -> None:
    mensajes = []

    class LLM:
        def invoke(self, messages, **kwargs):
            mensajes.append(str(messages[-1].content))
            texto = "Hay 12 cuentas y 3 cosechas nuevas.\nSegunda línea.\nTercera línea."
            return SimpleNamespace(content=texto)

    with pytest.raises(RedaccionError) as exc:
        redactar_seccion("Conclusiones", {}, llm=LLM(), num_ctx=1024, forma="vinetas")

    assert "12, 3" in mensajes[1] and "no escribas ningún número" in mensajes[1]
    assert "12, 3" in exc.value.mensaje
