"""La Delegación: el usuario encarga una tarea de palabra y se entera del resultado en Reposo."""

from aigis.adaptadores.falsos import LlamadaATool
from aigis.delegacion import Resultado

ENCARGO = "Revisa los logs del servidor de esta mañana y dime si hay errores."
ACUSE = "Vale, le pido a Claude que revise los logs del servidor; te aviso."


def _delegar(descripcion: str = "revisar los logs", encargo: str = ENCARGO) -> LlamadaATool:
    return LlamadaATool("delegar_tarea", {"descripcion": descripcion, "encargo": encargo})


async def _encargar(voz, *, acuse: str = ACUSE, **llamada):
    """Un Turno del usuario que pide una tarea; el LLM la delega y la acusa."""
    voz.stt.guion.append("pídele a Claude que revise los logs")
    voz.llm.guion += [_delegar(**llamada), acuse]
    await voz.pulsar()
    await voz.soltar()


async def test_pedir_una_tarea_la_delega_y_el_asistente_acusa_el_encargo(voz):
    await _encargar(voz)
    await voz.esperar(lambda: voz.tts.textos == [ACUSE])

    assert voz.agente.encargos == [ENCARGO]
    assert "delegar_tarea" in [t["function"]["name"] for t in voz.peticiones_llm[0]["tools"]]
    assert len(voz.peticiones_llm) == 2


RESULTADO = "En los logs hay tres errores de conexión con la base de datos, todos de las nueve."
AVISO = "Claude ha revisado los logs: hay tres errores de conexión con la base de datos."


def _peticiones_de_aviso(voz) -> list[dict]:
    """Las peticiones al LLM que llevan un aviso de Delegación para anunciar."""
    return [
        p for p in voz.peticiones_llm if "Delegación" in str(p["messages"][-1].get("content"))
    ]


async def test_el_resultado_se_anuncia_en_reposo_como_un_turno_del_asistente(voz):
    voz.agente.guion.append(Resultado(ok=True, texto=RESULTADO))
    await _encargar(voz)
    voz.llm.guion.append(AVISO)

    await voz.esperar(lambda: voz.historial[-1:] == [{"role": "assistant", "content": AVISO}])

    [peticion] = _peticiones_de_aviso(voz)
    aviso = peticion["messages"][-1]["content"]
    assert "revisar los logs" in aviso and RESULTADO in aviso
    assert voz.tts.textos == [ACUSE, AVISO]


async def test_el_aviso_no_suena_mientras_habla_el_asistente(voz):
    voz.tts.segundos_por_palabra = 0.2  # el acuse suena ~2 s; la Delegación termina antes
    voz.agente.guion.append(Resultado(ok=True, texto=RESULTADO))
    await _encargar(voz)
    voz.llm.guion.append(AVISO)

    await voz.esperar(lambda: voz.tts.textos[-1:] == [AVISO], timeout=8)
    await voz.esperar(lambda: voz.estados[-1] == "reposo")

    # El aviso es un Turno aparte, que empieza cuando el acuse ya ha terminado de sonar.
    assert voz.estados[-5:] == ["hablando", "reposo", "pensando", "hablando", "reposo"]
    assert voz.tts.textos == [ACUSE, AVISO]


async def test_el_aviso_no_suena_mientras_el_usuario_tiene_el_control_pulsado(voz):
    voz.agente.segundos = 0.5
    await _encargar(voz)
    await voz.esperar(lambda: voz.estados[-2:] == ["hablando", "reposo"])
    voz.stt.guion.append("")
    voz.llm.guion.append(AVISO)

    await voz.pulsar()
    await voz.durante(2.5)
    assert _peticiones_de_aviso(voz) == []

    await voz.soltar()
    await voz.esperar(lambda: voz.tts.textos[-1:] == [AVISO], timeout=5)
