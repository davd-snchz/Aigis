"""La Delegación: el usuario encarga una tarea de palabra y se entera del resultado en Reposo."""

from aigis.adaptadores.falsos import LlamadaATool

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
