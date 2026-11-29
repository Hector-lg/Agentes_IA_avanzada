"""Pruebas del loop ReAct con un LLM falso determinista (RP-10).

No se habla con Ollama. El falso responde un guion de ``AIMessage`` y el
grafo aplica tope, antirrepetición, evidencia, presupuesto y validación.
"""

from __future__ import annotations

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables.config import ensure_config
from langchain_core.tools import tool

from basecards.plataforma import (
    ResultadoValidacion,
    Settings,
    config_loop,
    construir_loop_react,
    estado_inicial,
)
from basecards.plataforma.guardrails import (
    AVISO_SIN_EVIDENCIA,
    MAX_REINTENTOS_VALIDACION,
    MOTIVO_EVIDENCIA_INSUFICIENTE,
    MOTIVO_OK,
    MOTIVO_PRESUPUESTO_CONTEXTO,
    MOTIVO_SALIDA_INVALIDA,
    MOTIVO_SIN_EVIDENCIA,
)


def _settings(**extra) -> Settings:
    base: dict = {"_env_file": None, "perfil": "S"}
    base.update(extra)
    return Settings(**base)


class LLMFalso:
    """Devuelve el guion en orden. ``bind_tools`` no cambia el guion."""

    def __init__(self, respuestas: list[AIMessage]) -> None:
        self.respuestas = respuestas
        self.vistos: list[list] = []
        self._i = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def invoke(self, mensajes, config=None, **kwargs):
        self.vistos.append(list(mensajes))
        indice = min(self._i, len(self.respuestas) - 1)
        self._i += 1
        return self.respuestas[indice]


class LLMSiempreHerramienta:
    """Pide ``buscar`` con un argumento distinto en cada vuelta."""

    def __init__(self) -> None:
        self.vistos: list[list] = []
        self.n = 0

    def bind_tools(self, tools, **kwargs):
        return self

    def invoke(self, mensajes, config=None, **kwargs):
        self.vistos.append(list(mensajes))
        self.n += 1
        return _ai_tools(_tool_call("buscar", {"q": str(self.n)}, f"c{self.n}"))


def _tool_call(nombre: str, args: dict, call_id: str) -> dict:
    return {"name": nombre, "args": args, "id": call_id, "type": "tool_call"}


def _ai_tools(*calls: dict, tokens: int | None = None) -> AIMessage:
    metadatos = {"prompt_eval_count": tokens} if tokens is not None else {}
    return AIMessage(content="", tool_calls=list(calls), response_metadata=metadatos)


def _textos(mensajes) -> str:
    return "\n".join(str(getattr(mensaje, "content", mensaje)) for mensaje in mensajes)


def _correr(
    llm,
    herramientas,
    *,
    settings: Settings | None = None,
    validador=None,
    max_pasos: int | None = None,
    mensajes: list | None = None,
    user_id: str | None = None,
):
    settings = settings or _settings()
    grafo = construir_loop_react(
        llm,
        herramientas,
        validador,
        max_pasos=max_pasos,
        settings=settings,
    )
    return grafo.invoke(
        estado_inicial(mensajes or [HumanMessage(content="pregunta")]),
        config_loop(settings, user_id=user_id),
    )


@tool
def buscar(q: str) -> str:
    """Busca un dato en el cubo de prueba."""
    return f"resultado:{q}"


@tool
def falla(q: str) -> str:
    """Falla a propósito para probar que el grafo no se cae."""
    raise RuntimeError("boom")


def test_llamada_repetida_se_bloquea_y_avisa_al_modelo() -> None:
    llm = LLMFalso(
        [
            _ai_tools(_tool_call("buscar", {"q": "a"}, "1")),
            _ai_tools(_tool_call("buscar", {"q": "a"}, "2")),
            AIMessage(content="listo"),
        ]
    )
    estado = _correr(llm, [buscar])
    assert [item["id"] for item in estado["llamadas"]] == ["1"]
    assert estado["llamadas"][0]["argumentos"] == {"q": "a"}
    assert "ya hubo una llamada igual" in _textos(llm.vistos[2])
    assert estado["motivo_cierre"] == MOTIVO_OK
    assert estado["requiere_revision_humana"] is False


def test_cierre_sin_herramientas_reintenta_y_luego_pide_revision() -> None:
    llm = LLMFalso(
        [
            AIMessage(content='{"ok": true}'),
            AIMessage(content='{"ok": true}'),
        ]
    )
    estado = _correr(llm, [buscar])
    assert len(llm.vistos) == 2
    assert AVISO_SIN_EVIDENCIA in _textos(llm.vistos[1])
    assert estado["llamadas"] == []
    assert estado["requiere_revision_humana"] is True
    assert estado["motivo_cierre"] == MOTIVO_SIN_EVIDENCIA
    assert estado["salida"] is None


def test_tope_de_pasos_cierra_con_revision_humana() -> None:
    settings = _settings()
    assert settings.max_pasos_react == 8
    ejecuciones: list[str] = []

    @tool("buscar")
    def buscar_contada(q: str) -> str:
        """Busca y registra la llamada real."""
        ejecuciones.append(q)
        return f"resultado:{q}"

    llm = LLMSiempreHerramienta()
    estado = _correr(llm, [buscar_contada], settings=settings)
    assert ejecuciones == [str(i) for i in range(1, 9)]
    assert len(estado["llamadas"]) == 8
    assert estado["pasos_usados"] == 8
    assert "9" not in {item["argumentos"]["q"] for item in estado["llamadas"]}
    assert estado["requiere_revision_humana"] is True
    assert estado["motivo_cierre"] == MOTIVO_EVIDENCIA_INSUFICIENTE


def test_respuesta_final_en_el_tope_no_pide_revision() -> None:
    llm = LLMFalso(
        [
            _ai_tools(_tool_call("buscar", {"q": "1"}, "1")),
            _ai_tools(_tool_call("buscar", {"q": "2"}, "2")),
            AIMessage(content="listo"),
        ]
    )
    estado = _correr(llm, [buscar], max_pasos=2)
    assert len(estado["llamadas"]) == 2
    assert estado["pasos_usados"] == 2
    assert estado["requiere_revision_humana"] is False
    assert estado["motivo_cierre"] == MOTIVO_OK


def test_error_de_herramienta_no_sale_del_grafo() -> None:
    llm = LLMFalso(
        [
            _ai_tools(_tool_call("falla", {"q": "x"}, "1")),
            AIMessage(content="sigo"),
        ]
    )
    estado = _correr(llm, [falla])
    assert len(estado["llamadas"]) == 1
    assert "boom" in estado["llamadas"][0]["resultado"]
    assert "boom" in _textos(llm.vistos[1])
    assert estado["motivo_cierre"] == MOTIVO_OK


def test_varias_tool_calls_en_una_vuelta_se_ejecutan_todas() -> None:
    llm = LLMFalso(
        [
            _ai_tools(
                _tool_call("buscar", {"q": "a"}, "1"),
                _tool_call("buscar", {"q": "b"}, "2"),
            ),
            AIMessage(content="listo"),
        ]
    )
    estado = _correr(llm, [buscar])
    assert [item["resultado"] for item in estado["llamadas"]] == [
        "resultado:a",
        "resultado:b",
    ]
    assert estado["pasos_usados"] == 1
    assert estado["motivo_cierre"] == MOTIVO_OK
    assert estado["requiere_revision_humana"] is False


def test_validador_devuelve_el_error_al_modelo() -> None:
    def validar(salida: dict, estado) -> ResultadoValidacion:
        if salida.get("ok") is True:
            return ResultadoValidacion(valido=True)
        return ResultadoValidacion(valido=False, error="falta el campo ok")

    llm = LLMFalso(
        [
            _ai_tools(_tool_call("buscar", {"q": "a"}, "1")),
            AIMessage(content="no es json"),
            AIMessage(content='{"ok": true}'),
        ]
    )
    estado = _correr(llm, [buscar], validador=validar)
    assert "falta el campo ok" in _textos(llm.vistos[2])
    assert estado["salida"] == {"ok": True}
    assert estado["motivo_cierre"] == MOTIVO_OK
    assert estado["requiere_revision_humana"] is False
    assert estado["reintentos_validacion"] == 1


def test_validador_agotado_pide_revision_humana() -> None:
    def validar(salida: dict, estado) -> ResultadoValidacion:
        return ResultadoValidacion(valido=False, error="esquema invalido")

    respuestas = [_ai_tools(_tool_call("buscar", {"q": "a"}, "1"))]
    respuestas.extend(
        AIMessage(content='{"respuesta": "mal"}') for _ in range(MAX_REINTENTOS_VALIDACION + 1)
    )
    llm = LLMFalso(respuestas)
    estado = _correr(llm, [buscar], validador=validar)
    assert "esquema invalido" in _textos(llm.vistos[2])
    assert estado["reintentos_validacion"] == MAX_REINTENTOS_VALIDACION
    assert estado["requiere_revision_humana"] is True
    assert estado["motivo_cierre"] == MOTIVO_SALIDA_INVALIDA
    assert estado["salida"] == {"respuesta": "mal"}


def test_presupuesto_resume_y_cierra_si_sigue_lleno() -> None:
    settings = _settings(llm_num_ctx=100, llm_ctx_alerta=0.8)
    llm = LLMFalso(
        [
            _ai_tools(_tool_call("buscar", {"q": "a"}, "1"), tokens=90),
            _ai_tools(_tool_call("buscar", {"q": "b"}, "2"), tokens=90),
        ]
    )
    estado = _correr(llm, [buscar], settings=settings)
    assert "Resumen del historial anterior" in _textos(estado["mensajes"])
    assert [item["id"] for item in estado["llamadas"]] == ["1"]
    assert estado["requiere_revision_humana"] is True
    assert estado["motivo_cierre"] == MOTIVO_PRESUPUESTO_CONTEXTO
    assert estado["historial_resumido"] is True


def test_presupuesto_cierra_si_el_resumen_no_cabe() -> None:
    settings = _settings(llm_num_ctx=50, llm_ctx_alerta=0.8)
    llm = LLMFalso([_ai_tools(_tool_call("buscar", {"q": "a"}, "1"), tokens=80)])
    estado = _correr(
        llm,
        [buscar],
        settings=settings,
        mensajes=[HumanMessage(content="x" * 1000)],
    )
    assert estado["llamadas"] == []
    assert estado["historial_resumido"] is True
    assert estado["requiere_revision_humana"] is True
    assert estado["motivo_cierre"] == MOTIVO_PRESUPUESTO_CONTEXTO


def test_bandera_del_modelo_se_conserva_como_referencia() -> None:
    llm = LLMFalso(
        [
            _ai_tools(_tool_call("buscar", {"q": "a"}, "1")),
            AIMessage(content='{"ok": true, "requiere_revision_humana": true}'),
        ]
    )
    estado = _correr(llm, [buscar])
    assert estado["salida"]["requiere_revision_humana"] is True
    assert estado["requiere_revision_humana"] is True
    assert estado["motivo_cierre"] == MOTIVO_OK


def test_config_loop_separa_concurrencia_e_identidad() -> None:
    settings = _settings(llm_max_concurrency=2, max_pasos_react=8)
    config = config_loop(
        settings,
        user_id="u1",
        roles=("analista",),
        area="riesgo",
        session_id="s1",
    )
    assert config["max_concurrency"] == 2
    assert config["recursion_limit"] == 40
    assert config["configurable"] == {
        "user_id": "u1",
        "roles": ["analista"],
        "area": "riesgo",
        "session_id": "s1",
    }
    assert "user_id" not in config


def test_identidad_viaja_en_config_no_en_los_argumentos() -> None:
    vistos: dict[str, str | None] = {}

    @tool
    def eco(q: str) -> str:
        """Lee la identidad desde el config de la ejecución."""
        configurable = ensure_config().get("configurable") or {}
        vistos["user_id"] = configurable.get("user_id")
        return str(configurable.get("user_id"))

    llm = LLMFalso(
        [
            _ai_tools(_tool_call("eco", {"q": "spoof"}, "1")),
            AIMessage(content="listo"),
        ]
    )
    estado = _correr(llm, [eco], user_id="analista-1")
    assert vistos["user_id"] == "analista-1"
    assert estado["llamadas"][0]["argumentos"] == {"q": "spoof"}
    assert estado["llamadas"][0]["resultado"] == "analista-1"
