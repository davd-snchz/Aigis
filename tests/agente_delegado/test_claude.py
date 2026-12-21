"""El Agente delegado `claude` por el borde del puerto: `ejecutar(encargo) -> Resultado`.

El `query` del Claude Agent SDK se sustituye por un guion que entrega los mismos
mensajes y errores que el SDK real (sus tipos `ResultMessage` y `ResultError`):
no se llama a la API de Anthropic.
"""

import asyncio

import pytest
from claude_agent_sdk import ClaudeAgentOptions, ResultError, ResultMessage

from aigis import configuracion as cfg
from aigis.adaptadores.claude import AgenteClaude
from aigis.delegacion import Resultado


def config(**cambios) -> cfg.AgenteClaude:
    datos = {
        "tipo": "claude",
        "max_turns": 7,
        "max_budget_usd": 0.5,
        "herramientas_permitidas": ["Read", "Grep"],
    } | cambios
    return cfg.AgenteClaude.model_validate(datos, context={"entorno": {"ANTHROPIC_API_KEY": "x"}})


def resultado(subtype: str = "success", *, is_error: bool = False, **campos) -> ResultMessage:
    """Un `ResultMessage` como los que emite el CLI al acabar."""
    return ResultMessage(
        subtype=subtype,
        duration_ms=1000,
        duration_api_ms=800,
        is_error=is_error,
        num_turns=campos.pop("num_turns", 1),
        session_id="sesion",
        **campos,
    )


class SdkConGuion:
    """Sustituye a `claude_agent_sdk.query`: entrega `mensajes` y luego lanza `error`, si lo hay.

    Si `colgado`, tras los mensajes se queda trabajando hasta que lo cancelen.
    """

    def __init__(self, *mensajes, error: Exception | None = None, colgado: bool = False):
        self.mensajes = mensajes
        self.error = error
        self.colgado = colgado
        self.llamadas: list[tuple[str, ClaudeAgentOptions]] = []
        self.trabajando = asyncio.Event()
        self.detenido = False

    async def __call__(self, *, prompt: str, options: ClaudeAgentOptions):
        self.llamadas.append((prompt, options))
        try:
            for mensaje in self.mensajes:
                yield mensaje
            if self.error:
                raise self.error
            if self.colgado:
                self.trabajando.set()
                await asyncio.Event().wait()
        finally:
            self.detenido = True

    @property
    def opciones(self) -> ClaudeAgentOptions:
        [(_, opciones)] = self.llamadas
        return opciones


async def test_un_encargo_terminado_devuelve_el_texto_final_del_agente():
    sdk = SdkConGuion(resultado(result="Los logs están limpios."))
    agente = AgenteClaude(config(), consultar=sdk)

    assert await agente.ejecutar("revisa los logs") == Resultado(ok=True, texto="Los logs están limpios.")
    [(prompt, _)] = sdk.llamadas
    assert prompt == "revisa los logs"


def test_tipo_claude_crea_el_agente_sobre_el_agent_sdk():
    from aigis.delegacion import crear_agente_delegado

    assert isinstance(crear_agente_delegado(config()), AgenteClaude)


async def test_el_agente_trabaja_con_los_limites_y_las_herramientas_de_la_configuracion():
    sdk = SdkConGuion(resultado(result="hecho"))
    agente = AgenteClaude(config(max_turns=7, max_budget_usd=0.5, herramientas_permitidas=["Read", "Grep"]), consultar=sdk)

    await agente.ejecutar("revisa los logs")

    assert sdk.opciones.max_turns == 7
    assert sdk.opciones.max_budget_usd == 0.5
    assert sdk.opciones.tools == ["Read", "Grep"]
    assert sdk.opciones.allowed_tools == ["Read", "Grep"]


async def test_el_agente_nunca_pide_permiso_ni_confirmacion_a_mitad_de_tarea():
    sdk = SdkConGuion(resultado(result="hecho"))

    await AgenteClaude(config(), consultar=sdk).ejecutar("revisa los logs")

    opciones = sdk.opciones
    # Lo no aprobado se deniega sin preguntar, y no hay quien conteste.
    assert opciones.permission_mode == "dontAsk"
    assert opciones.can_use_tool is None
    assert opciones.permission_prompt_tool_name is None
    assert "AskUserQuestion" not in opciones.tools
    # Ni los settings ni los MCP del usuario pueden volver a activar preguntas o hooks.
    assert opciones.setting_sources == []
    assert opciones.strict_mcp_config is True


def fin_con_error(subtype: str, *, errors: list[str], result: str | None = None) -> tuple[ResultMessage, ResultError]:
    """Cómo acaba el SDK una sesión fallida: entrega el `ResultMessage` y luego lanza `ResultError`."""
    datos = {
        "type": "result",
        "subtype": subtype,
        "is_error": True,
        "errors": errors,
        "result": result,
        "session_id": "sesion",
    }
    mensaje = resultado(subtype, is_error=True, errors=errors, result=result)
    return mensaje, ResultError(f"Claude Code returned an error result: {'; '.join(errors)}", data=datos, exit_code=1)


async def test_al_llegar_al_limite_de_turnos_el_resultado_es_un_fallo_que_lo_dice():
    mensaje, error = fin_con_error("error_max_turns", errors=["Reached maximum number of turns (7)"])
    sdk = SdkConGuion(mensaje, error=error)

    hecho = await AgenteClaude(config(max_turns=7), consultar=sdk).ejecutar("revisa los logs")

    assert hecho == Resultado(ok=False, texto="Se ha quedado sin turnos: ha llegado al límite de 7 sin terminar.")


async def test_al_llegar_al_limite_de_presupuesto_el_resultado_es_un_fallo_que_lo_dice():
    mensaje, error = fin_con_error("error_max_budget_usd", errors=["Reached maximum budget ($0.5)"])
    sdk = SdkConGuion(mensaje, error=error)

    hecho = await AgenteClaude(config(max_budget_usd=0.5), consultar=sdk).ejecutar("revisa los logs")

    assert hecho == Resultado(
        ok=False, texto="Se ha quedado sin presupuesto: ha llegado al límite de 0,5 dólares sin terminar."
    )


@pytest.mark.parametrize(
    ("subtype", "errors", "result", "motivo"),
    [
        ("error_during_execution", ["Tool Bash is not available"], None, "Tool Bash is not available"),
        # Un fallo de la API llega como `success` con `is_error` y la explicación en `result`.
        ("success", [], "API Error: 529 Overloaded", "API Error: 529 Overloaded"),
    ],
)
async def test_cualquier_otro_fallo_del_agente_es_un_resultado_fallido_con_lo_que_dice_el_sdk(
    subtype, errors, result, motivo
):
    mensaje, error = fin_con_error(subtype, errors=errors, result=result)
    sdk = SdkConGuion(mensaje, error=error)

    hecho = await AgenteClaude(config(), consultar=sdk).ejecutar("revisa los logs")

    assert hecho == Resultado(ok=False, texto=f"Ha fallado: {motivo}")


async def test_si_la_sesion_acaba_sin_resultado_el_encargo_falla():
    sdk = SdkConGuion()

    hecho = await AgenteClaude(config(), consultar=sdk).ejecutar("revisa los logs")

    assert hecho == Resultado(ok=False, texto="Ha fallado: la sesión de Claude terminó sin resultado")


async def test_cancelar_la_tarea_de_asyncio_detiene_al_agente():
    sdk = SdkConGuion(colgado=True)
    trabajo = asyncio.create_task(AgenteClaude(config(), consultar=sdk).ejecutar("revisa los logs"))
    await asyncio.wait_for(sdk.trabajando.wait(), 1)

    trabajo.cancel()

    with pytest.raises(asyncio.CancelledError):
        await trabajo
    assert sdk.detenido
