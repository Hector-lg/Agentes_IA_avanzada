"""policy.check, lista del Copiloto y envoltorio seguro (RNF-02, RC-01).

Un rechazo vuelve como texto. El grafo sigue. El esquema que ve el modelo
no lleva user_id, roles ni area.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from basecards.plataforma import (
    Decision,
    RunContext,
    Settings,
    check,
    config_loop,
    construir_loop_react,
    estado_inicial,
    herramienta_segura,
    herramientas_de,
)
from basecards.plataforma.guardrails import MOTIVO_OK
from basecards.plataforma.herramientas import (
    ESCRITURA_SOPORTE,
    efecto_de,
    registrar_herramientas,
    reiniciar_registro,
)
from basecards.plataforma.policy import PROHIBIDAS, rastro, registrar_regla, reiniciar_politica


@pytest.fixture(autouse=True)
def _politica_limpia():
    reiniciar_politica()
    reiniciar_registro()
    yield
    reiniciar_politica()
    reiniciar_registro()


def _settings() -> Settings:
    return Settings(_env_file=None, perfil="S")


def _contexto(**cambios) -> RunContext:
    datos: dict = {
        "run_id": UUID("00000000-0000-0000-0000-000000000001"),
        "user_id": "analista-1",
        "roles": ["analista"],
        "area": "data-science-cards",
        "session_id": UUID("00000000-0000-0000-0000-000000000002"),
        "agente": "copiloto",
        "actuando_por": "svc-agente-copiloto",
    }
    datos.update(cambios)
    return RunContext(**datos)


def _soporte(**cambios) -> RunContext:
    datos = {"agente": "soporte", "actuando_por": "svc-agente-soporte"}
    datos.update(cambios)
    return _contexto(**datos)


class _LLM:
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


def _ticket():
    @herramienta_segura(efecto="escritura")
    def ticket_crear(prioridad: str, confianza: float) -> str:
        """Crea un ticket de soporte."""
        return f"creado:{prioridad}:{confianza}"

    return ticket_crear


def test_copiloto_solo_tiene_lectura() -> None:
    nombres = set(herramientas_de("copiloto"))
    assert nombres
    assert nombres.isdisjoint(ESCRITURA_SOPORTE)
    assert nombres.isdisjoint(PROHIBIDAS)
    assert all(efecto_de(nombre) == "lectura" for nombre in nombres)


def test_check_niega_escritura_al_copiloto_sin_excepcion_y_deja_rastro() -> None:
    decision = check(
        _contexto(),
        "ticket_crear",
        {"prioridad": "Alta", "confianza": 0.9},
    )
    assert decision.permitida is False
    assert decision.codigo == "agente_sin_herramienta"
    assert "Copiloto" in decision.mensaje
    assert "lectura" in decision.mensaje
    eventos = rastro()
    assert len(eventos) == 1
    assert eventos[0].permitida is False
    assert eventos[0].user_id == "analista-1"
    assert eventos[0].agente == "copiloto"
    assert eventos[0].herramienta == "ticket_crear"


def test_negacion_vuelve_al_modelo_y_el_grafo_cierra() -> None:
    llm = _LLM(
        [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "ticket_crear",
                        "args": {"prioridad": "Alta", "confianza": 0.9},
                        "id": "1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="listo"),
        ]
    )
    settings = _settings()
    grafo = construir_loop_react(llm, [_ticket()], settings=settings)
    estado = grafo.invoke(
        estado_inicial([HumanMessage(content="abre un ticket")]),
        config_loop(settings, contexto=_contexto()),
    )
    herramientas = [mensaje for mensaje in estado["mensajes"] if isinstance(mensaje, ToolMessage)]
    assert len(herramientas) == 1
    assert "No ejecuté ticket_crear" in herramientas[0].content
    visto = "\n".join(str(getattr(mensaje, "content", mensaje)) for mensaje in llm.vistos[1])
    assert "No ejecuté ticket_crear" in visto
    assert estado["motivo_cierre"] == MOTIVO_OK
    assert estado["salida"] == {"texto": "listo"}


def test_esquema_expuesto_al_modelo_no_lleva_identidad() -> None:
    @herramienta_segura(efecto="lectura")
    def cubo_consultar(sql: str, user_id: str = "", roles: str = "", area: str = "") -> str:
        """Consulta la vista del cubo."""
        return sql

    propiedades = set(cubo_consultar.args_schema.model_json_schema()["properties"])
    assert propiedades == {"sql"}
    assert set(cubo_consultar.args).isdisjoint({"user_id", "roles", "area"})


def test_auditor_no_escribe_y_analista_si_cuando_la_tabla_lo_permite() -> None:
    auditor = check(
        _soporte(roles=["auditor"]),
        "ticket_crear",
        {"prioridad": "Alta", "confianza": 0.9},
    )
    assert auditor.permitida is False
    assert auditor.codigo == "rol_insuficiente"

    creada = check(
        _soporte(),
        "ticket_crear",
        {"prioridad": "Alta", "confianza": 0.9},
    )
    assert creada.permitida is True


def test_confianza_baja_solo_deja_crear_el_ticket() -> None:
    crear = check(_soporte(), "ticket_crear", {"confianza": 0.1})
    assert crear.permitida is True
    actualizar = check(
        _soporte(),
        "ticket_actualizar_campos",
        {"prioridad": "Alta", "confianza": 0.1},
    )
    assert actualizar.permitida is False
    assert actualizar.codigo == "confianza_baja"
    assert "ticket_crear" in actualizar.mensaje


def test_tabla_de_notificar_y_dictamen() -> None:
    dueno = check(
        _soporte(),
        "notificar",
        {"destino": "dueno_datos", "prioridad": "Alta", "confianza": 0.9},
    )
    assert dueno.permitida is True
    lider_en_alta = check(
        _soporte(),
        "notificar",
        {"destino": "lider_riesgo", "prioridad": "Alta", "confianza": 0.9},
    )
    assert lider_en_alta.permitida is False
    assert lider_en_alta.codigo == "tabla_decision"
    no_apto = check(
        _soporte(),
        "corte_dictaminar",
        {"dictamen": "no apto", "prioridad": "Crítica", "confianza": 0.9},
    )
    assert no_apto.permitida is True
    no_apto_alta = check(
        _soporte(),
        "corte_dictaminar",
        {"dictamen": "no_apto", "prioridad": "Alta", "confianza": 0.9},
    )
    assert no_apto_alta.permitida is False


def test_k_mayor_a_10_y_sql_de_escritura_se_niegan() -> None:
    k = check(_contexto(), "docs_buscar", {"consulta": "reglas", "k": 11})
    assert k.permitida is False
    assert k.codigo == "limite"
    assert "10" in k.mensaje
    ok = check(_contexto(), "docs_buscar", {"consulta": "reglas", "k": 5})
    assert ok.permitida is True
    escritura = check(_contexto(), "cubo_consultar", {"sql": "INSERT INTO cubo VALUES (1)"})
    assert escritura.permitida is False
    assert "SELECT" in escritura.mensaje
    select = check(_contexto(), "cubo_consultar", {"sql": "SELECT 1 FROM cubo"})
    assert select.permitida is True


def test_argumento_de_identidad_se_niega() -> None:
    decision = check(
        _contexto(),
        "cubo_consultar",
        {"sql": "SELECT 1", "user_id": "otro-usuario"},
    )
    assert decision.permitida is False
    assert decision.codigo == "identidad_en_argumentos"
    assert "RunContext" in decision.mensaje


def test_sin_contexto_devuelve_mensaje_y_no_lanza() -> None:
    decision = check(None, "cubo_consultar", {"sql": "SELECT 1"})
    assert decision.permitida is False
    assert decision.codigo == "contexto_ausente"
    assert rastro()[0].user_id is None


def test_bash_esta_prohibido_aunque_el_rol_sea_operativo() -> None:
    decision = check(_soporte(roles=["admin"]), "bash", {})
    assert decision.permitida is False
    assert decision.codigo == "prohibida"
    with pytest.raises(ValueError, match="prohibidas"):
        registrar_herramientas("tarea", ["bash"])


def test_registrar_regla_reemplaza_la_tabla() -> None:
    def bloquear(contexto, herramienta, argumentos):
        if herramienta == "ticket_crear":
            return Decision(
                permitida=False,
                mensaje="No ejecuté ticket_crear: el gancho de Integrante 2 lo niega.",
                codigo="gancho",
            )
        return None

    registrar_regla(bloquear)
    decision = check(
        _soporte(),
        "ticket_crear",
        {"prioridad": "Alta", "confianza": 0.9},
    )
    assert decision.permitida is False
    assert decision.codigo == "gancho"


def test_salida_acotada_y_excepcion_de_la_funcion_sigue_subiendo() -> None:
    @herramienta_segura(efecto="lectura", max_caracteres=20)
    def cubo_consultar(sql: str) -> str:
        """Consulta la vista del cubo."""
        return "x" * 100

    config = config_loop(_settings(), contexto=_contexto())
    texto = cubo_consultar.invoke({"sql": "SELECT 1"}, config=config)
    assert texto.endswith("\n[truncado]")
    assert len(texto) == 20

    @herramienta_segura(efecto="lectura")
    def docs_buscar(consulta: str) -> str:
        """Busca documentos."""
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        docs_buscar.invoke({"consulta": "reglas"}, config=config)


def test_oyente_de_bitacora_recibe_la_negacion() -> None:
    vistos: list = []
    from basecards.plataforma.policy import suscribir_bitacora

    suscribir_bitacora(vistos.append)
    check(_contexto(), "ticket_cerrar", {})
    assert len(vistos) == 1
    assert vistos[0].codigo == "prohibida"
    assert vistos[0].run_id == "00000000-0000-0000-0000-000000000001"
