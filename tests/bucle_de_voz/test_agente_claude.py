"""El Agente delegado `claude` dentro del Bucle de voz, de punta a punta.

El Bucle de voz se monta con `[agente_delegado] tipo = "claude"`, con la misma
fábrica que en producción. Solo se sustituye el borde con el exterior: el `query`
del Claude Agent SDK, por un guion que entrega los mismos mensajes y errores que
el SDK real (sus tipos `ResultMessage` y `ResultError`). No se llama a la API de
Anthropic. Se observa lo que ve el usuario: el aviso que el LLM anuncia y la
Delegación que recibe la app.
"""

import asyncio
import os

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    RateLimitEvent,
    RateLimitInfo,
    ResultError,
    ResultMessage,
    TextBlock,
)

from eclipse.adaptadores import claude
from eclipse.adaptadores.falsos import LlamadaATool
from tests.bucle_de_voz.costura import Costura

ENCARGO = "Revisa los logs del servidor de esta mañana y dime si hay errores."


class SdkConGuion:
    """Sustituye a `claude_agent_sdk.query`: entrega `mensajes` y luego lanza `error`, si lo hay.

    Si `colgado`, tras los mensajes se queda trabajando hasta que lo cancelen.
    """

    def __init__(self):
        self.mensajes: tuple = ()
        self.error: Exception | None = None
        self.colgado = False
        self.llamadas: list[tuple[str, ClaudeAgentOptions]] = []
        self.trabajando = asyncio.Event()
        self.detenido = False

    def guion(self, *mensajes, error: Exception | None = None, colgado: bool = False):
        self.mensajes, self.error, self.colgado = mensajes, error, colgado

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


@pytest.fixture
def sdk(monkeypatch) -> SdkConGuion:
    guion = SdkConGuion()
    monkeypatch.setattr(claude, "query", guion)
    return guion


@pytest.fixture
async def voz(config_de_prueba, monkeypatch, sdk):
    """El Bucle de voz con el Agente delegado `claude`, limitado a 7 turnos, 0,5 dólares y `journalctl`."""
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-de-prueba")
    config_de_prueba.datos["agente_delegado"] = {
        "tipo": "claude",
        "credencial": "suscripcion",
        "max_turns": 7,
        "max_budget_usd": 0.5,
        "herramientas_permitidas": ["Read", "Grep", "Bash(journalctl:*)"],
    }
    async with Costura(config_de_prueba.cargar()) as costura:
        yield costura
        await costura.delegaciones.cerrar()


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


def fin_con_error(
    subtype: str, *, errors: list[str], result: str | None = None
) -> tuple[ResultMessage, ResultError]:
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
    return mensaje, ResultError(
        f"Claude Code returned an error result: {'; '.join(errors)}", data=datos, exit_code=1
    )


async def _encargar(voz):
    """El usuario pide una tarea; el LLM la delega en Claude y la acusa."""
    voz.stt.guion.append("pídele a Claude que revise los logs")
    voz.llm.guion += [
        LlamadaATool("delegar_tarea", {"descripcion": "revisar los logs", "encargo": ENCARGO}),
        "Vale, se lo pido a Claude.",
    ]
    await voz.pulsar()
    await voz.soltar()


def _eventos_de_delegacion(voz) -> list[dict]:
    return [d for d in voz.mensajes_al_cliente("server-message") if d.get("tipo") == "delegacion"]


async def _resultado_en_la_app(voz) -> dict:
    """El Resultado de la Delegación tal como llega a la app al terminar."""
    await voz.esperar(lambda: any(e["evento"] == "estado" for e in _eventos_de_delegacion(voz)))
    [cambio] = [e for e in _eventos_de_delegacion(voz) if e["evento"] == "estado"]
    return cambio["delegacion"]["resultado"]


async def test_un_encargo_terminado_se_anuncia_con_el_texto_final_de_claude(voz, sdk):
    sdk.guion(resultado(result="Los logs están limpios."))

    await _encargar(voz)
    voz.llm.guion.append("Claude dice que los logs están limpios.")

    assert await _resultado_en_la_app(voz) == {"ok": True, "texto": "Los logs están limpios."}
    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Claude dice que los logs están limpios."])
    aviso = voz.peticiones_llm[-1]["messages"][-1]["content"]
    assert "Los logs están limpios." in aviso
    [(prompt, _)] = sdk.llamadas
    assert prompt == ENCARGO
    [alta, *_] = _eventos_de_delegacion(voz)
    assert alta["delegacion"]["agente"] == "Claude"


async def test_claude_trabaja_con_los_limites_y_las_herramientas_de_la_configuracion(voz, sdk):
    sdk.guion(resultado(result="hecho"))

    await _encargar(voz)
    await _resultado_en_la_app(voz)

    assert sdk.opciones.max_turns == 7
    assert sdk.opciones.max_budget_usd == 0.5
    # `tools` (las que existen) lleva el nombre; `allowed_tools` (las aprobadas), la regla.
    # En `dontAsk`, cualquier Bash que no case con `journalctl` se deniega.
    assert sdk.opciones.tools == ["Read", "Grep", "Bash"]
    assert sdk.opciones.allowed_tools == ["Read", "Grep", "Bash(journalctl:*)"]


def entorno_del_cli(opciones: ClaudeAgentOptions) -> dict[str, str]:
    """El entorno con el que el SDK lanza su CLI: el del backend con `options.env` encima.

    Así lo monta `SubprocessCLITransport.connect` (claude-agent-sdk 0.2.200). El CLI trata
    una variable vacía como ausente (comprobado con `claude auth status`).
    """
    return {k: v for k, v in {**os.environ, **opciones.env}.items() if v}


@pytest.mark.parametrize(
    ("credencial", "recibe", "no_recibe"),
    [
        ("suscripcion", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY"),
        ("api_key", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"),
    ],
)
async def test_claude_recibe_solo_la_credencial_elegida_aunque_el_entorno_tenga_las_dos(
    config_de_prueba, monkeypatch, sdk, credencial, recibe, no_recibe
):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-de-prueba")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-de-prueba")
    config_de_prueba.datos["agente_delegado"] = {
        "tipo": "claude",
        "credencial": credencial,
        "max_turns": 7,
        "max_budget_usd": 0.5,
        "herramientas_permitidas": ["Read"],
    }
    sdk.guion(resultado(result="hecho"))

    async with Costura(config_de_prueba.cargar()) as voz:
        await _encargar(voz)
        await _resultado_en_la_app(voz)
        await voz.delegaciones.cerrar()

    entorno = entorno_del_cli(sdk.opciones)
    assert entorno[recibe] == os.environ[recibe]
    assert no_recibe not in entorno


async def test_claude_nunca_pide_permiso_ni_confirmacion_a_mitad_de_tarea(voz, sdk):
    sdk.guion(resultado(result="hecho"))

    await _encargar(voz)
    await _resultado_en_la_app(voz)

    opciones = sdk.opciones
    # Lo no aprobado se deniega sin preguntar, y no hay quien conteste.
    assert opciones.permission_mode == "dontAsk"
    assert opciones.can_use_tool is None
    assert opciones.permission_prompt_tool_name is None
    assert "AskUserQuestion" not in opciones.tools
    # Ni los settings ni los MCP del usuario pueden volver a activar preguntas o hooks.
    assert opciones.setting_sources == []
    assert opciones.strict_mcp_config is True


async def test_claude_trabaja_desde_el_home_del_usuario(voz, sdk, monkeypatch, tmp_path):
    # «Mi carpeta de código» se busca desde el home, no desde donde corre el backend.
    monkeypatch.setenv("HOME", str(tmp_path))
    sdk.guion(resultado(result="hecho"))

    await _encargar(voz)
    await _resultado_en_la_app(voz)

    assert sdk.opciones.cwd == tmp_path


async def test_al_llegar_al_limite_de_turnos_la_delegacion_falla_y_lo_dice(voz, sdk):
    mensaje, error = fin_con_error("error_max_turns", errors=["Reached maximum number of turns (7)"])
    sdk.guion(mensaje, error=error)

    await _encargar(voz)

    assert await _resultado_en_la_app(voz) == {
        "ok": False,
        "texto": "Se ha quedado sin turnos: ha llegado al límite de 7 sin terminar.",
    }


async def test_al_llegar_al_limite_de_presupuesto_la_delegacion_falla_y_lo_dice(voz, sdk):
    mensaje, error = fin_con_error("error_max_budget_usd", errors=["Reached maximum budget ($0.5)"])
    sdk.guion(mensaje, error=error)

    await _encargar(voz)

    assert await _resultado_en_la_app(voz) == {
        "ok": False,
        "texto": "Se ha quedado sin presupuesto: ha llegado al límite de 0,5 dólares sin terminar.",
    }


LIMITE_AGOTADO = "You've hit your limit · resets 3pm (Europe/Madrid)"

LIMITE_RECHAZADO = RateLimitEvent(
    rate_limit_info=RateLimitInfo(status="rejected", resets_at=1798000000, rate_limit_type="five_hour"),
    uuid="evento",
    session_id="sesion",
)
"""El CLI avisa con un `rate_limit_event` al cambiar el estado del límite de la suscripción."""

AVISO_DE_LIMITE = AssistantMessage(
    content=[TextBlock(text=LIMITE_AGOTADO)], model="<synthetic>", error="rate_limit"
)
"""El turno que el CLI escribe en lugar de la respuesta cuando la API lo rechaza por el límite."""


@pytest.mark.parametrize("senal", [LIMITE_RECHAZADO, AVISO_DE_LIMITE], ids=["evento", "mensaje"])
async def test_al_agotar_el_limite_de_la_suscripcion_la_delegacion_falla_y_lo_dice(voz, sdk, senal):
    mensaje, error = fin_con_error("success", errors=[], result=LIMITE_AGOTADO)
    sdk.guion(senal, mensaje, error=error)

    await _encargar(voz)

    assert await _resultado_en_la_app(voz) == {
        "ok": False,
        "texto": "Se ha agotado el límite de tu suscripción de Claude.",
    }


@pytest.mark.parametrize(
    ("subtype", "errors", "result", "motivo"),
    [
        ("error_during_execution", ["Tool Bash is not available"], None, "Tool Bash is not available"),
        # Un fallo de la API llega como `success` con `is_error` y la explicación en `result`.
        ("success", [], "API Error: 529 Overloaded", "API Error: 529 Overloaded"),
    ],
)
async def test_cualquier_otro_fallo_de_claude_es_una_delegacion_fallida_con_lo_que_dice_el_sdk(
    voz, sdk, subtype, errors, result, motivo
):
    mensaje, error = fin_con_error(subtype, errors=errors, result=result)
    sdk.guion(mensaje, error=error)

    await _encargar(voz)

    assert await _resultado_en_la_app(voz) == {"ok": False, "texto": f"Ha fallado: {motivo}"}


async def test_si_la_sesion_de_claude_acaba_sin_resultado_la_delegacion_falla(voz, sdk):
    sdk.guion()

    await _encargar(voz)

    assert await _resultado_en_la_app(voz) == {
        "ok": False,
        "texto": "Ha fallado: la sesión de Claude terminó sin resultado",
    }


async def test_cancelar_la_tarea_detiene_a_claude(voz, sdk):
    sdk.guion(colgado=True)
    await _encargar(voz)
    await asyncio.wait_for(sdk.trabajando.wait(), 5)
    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Vale, se lo pido a Claude."])

    voz.stt.guion.append("cancela lo de los logs")
    voz.llm.guion += [LlamadaATool("cancelar_tarea", {"tarea": "los logs"}), "Cancelada."]
    await voz.pulsar()
    await voz.soltar()

    await voz.esperar(lambda: sdk.detenido)
    await voz.esperar(
        lambda: [e["delegacion"]["estado"] for e in _eventos_de_delegacion(voz)][-1:] == ["cancelada"]
    )
