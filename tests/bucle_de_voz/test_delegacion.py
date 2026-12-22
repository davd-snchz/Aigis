"""La Delegación: el usuario encarga una tarea de palabra y se entera del resultado en Reposo."""

import asyncio
import json
from datetime import datetime, timezone

from eclipse.adaptadores.falsos import LlamadaATool
from eclipse.configuracion import TOKENS_DE_CONTEXTO_POR_DEFECTO
from eclipse.contexto import tokens_estimados
from eclipse.delegacion import GestorDeDelegaciones, Resultado, crear_agente_delegado
from eclipse.thresholds import RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA
from tests.bucle_de_voz.costura import Costura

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


async def test_con_varios_avisos_pendientes_sale_uno_por_reposo_en_orden_de_llegada(voz):
    voz.agente.guion += [
        Resultado(ok=True, texto="Logs revisados."),
        Resultado(ok=True, texto="Tests en verde."),
    ]
    voz.llm.guion += [
        _delegar("revisar los logs"),
        "Vale, le pido a Claude que revise los logs.",
        _delegar("pasar los tests", "Pasa los tests del repositorio."),
        "Vale, le pido a Claude que pase los tests.",
        "Los logs están revisados.",
        "Los tests están en verde.",
    ]
    voz.stt.guion += ["revisa los logs", "y pasa los tests", ""]
    for acuses in (1, 2):
        await voz.pulsar()
        await voz.soltar()
        await voz.esperar(
            lambda: voz.estados.count("hablando") == acuses and voz.estados[-1] == "reposo"
        )
    # Con el control pulsado no hay Reposo: los dos avisos se acumulan en la bandeja.
    await voz.pulsar()
    await voz.esperar(lambda: len(voz.agente.encargos) == 2)
    await voz.durante(0.3)
    await voz.soltar()

    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Los tests están en verde."], timeout=8)

    primero, segundo = _peticiones_de_aviso(voz)
    assert "revisar los logs" in primero["messages"][-1]["content"]
    assert "pasar los tests" in segundo["messages"][-1]["content"]
    # El segundo aviso es otro Turno: llega cuando el primero ya se ha dicho.
    assert segundo["messages"][-2] == {"role": "assistant", "content": "Los logs están revisados."}
    assert voz.tts.textos[-2:] == ["Los logs están revisados.", "Los tests están en verde."]


async def _aviso_de_una_delegacion_que_falla(voz, fallo) -> str:
    voz.agente.guion.append(fallo)
    await _encargar(voz)
    voz.llm.guion.append("Claude no ha podido revisar los logs.")
    await voz.esperar(lambda: _peticiones_de_aviso(voz))
    [peticion] = _peticiones_de_aviso(voz)
    return peticion["messages"][-1]["content"]


async def test_una_delegacion_fallida_se_anuncia_con_su_motivo(voz):
    motivo = "no tengo permiso para leer /var/log"

    aviso = await _aviso_de_una_delegacion_que_falla(voz, Resultado(ok=False, texto=motivo))

    assert "fallado" in aviso and motivo in aviso
    assert "terminado" not in aviso


async def test_si_el_agente_delegado_se_rompe_la_delegacion_se_anuncia_como_fallida(voz):
    aviso = await _aviso_de_una_delegacion_que_falla(voz, ConnectionError("sin conexión con la API"))

    assert "fallado" in aviso and "sin conexión con la API" in aviso


async def test_un_aviso_interrumpido_cuenta_como_entregado_y_no_se_repite(voz):
    voz.agente.guion.append(Resultado(ok=True, texto=RESULTADO))
    voz.tts.segundos_por_palabra = 0.2
    await _encargar(voz)
    voz.llm.guion.append("Claude ha revisado los logs. Hay tres errores de conexión de las nueve.")
    await voz.esperar(lambda: _peticiones_de_aviso(voz), timeout=6)
    await voz.esperar(lambda: voz.estados[-1] == "hablando")
    await voz.durante(1.4)  # ya ha dicho la primera frase, de cinco palabras

    await voz.mensaje_cliente("callar")
    await voz.durante(2.5)

    assert len(_peticiones_de_aviso(voz)) == 1
    assert voz.historial[-1] == {"role": "assistant", "content": "Claude ha revisado los logs.—"}


async def test_una_interrupcion_no_cancela_un_trabajo_ya_lanzado(voz):
    voz.agente.segundos = 1.5
    voz.agente.guion.append(Resultado(ok=True, texto=RESULTADO))
    voz.tts.segundos_por_palabra = 0.2
    await _encargar(voz)
    await voz.esperar(lambda: voz.estados[-1:] == ["hablando"])
    await voz.durante(0.5)

    await voz.mensaje_cliente("callar")
    voz.tts.segundos_por_palabra = 0.05
    voz.llm.guion.append(AVISO)

    await voz.esperar(lambda: voz.tts.textos[-1:] == [AVISO], timeout=6)
    [peticion] = _peticiones_de_aviso(voz)
    assert RESULTADO in peticion["messages"][-1]["content"]


async def test_sin_dispositivo_activo_el_aviso_espera_y_suena_en_el_primer_reposo_al_reconectar(
    config_de_prueba,
):
    configuracion = config_de_prueba.cargar()
    async with Costura(configuracion) as primera:
        primera.agente.segundos = 0.5
        primera.agente.guion.append(Resultado(ok=True, texto=RESULTADO))
        await _encargar(primera)
        await primera.esperar(lambda: primera.tts.textos == [ACUSE])
    agente, delegaciones = primera.agente, primera.delegaciones

    await asyncio.sleep(1.5)  # la Delegación termina sin nadie conectado
    assert agente.encargos == [ENCARGO]
    assert _peticiones_de_aviso(primera) == []

    async with Costura(configuracion, agente=agente, delegaciones=delegaciones) as segunda:
        segunda.llm.guion.append(AVISO)
        await segunda.esperar(lambda: segunda.tts.textos == [AVISO])

    [peticion] = _peticiones_de_aviso(segunda)
    assert RESULTADO in peticion["messages"][-1]["content"]


def _eventos_de_delegacion(voz) -> list[dict]:
    return [d for d in voz.mensajes_al_cliente("server-message") if d.get("tipo") == "delegacion"]


async def test_la_app_recibe_el_alta_el_cambio_de_estado_con_el_resultado_y_el_anuncio(voz):
    voz.agente.segundos = 0.3
    voz.agente.guion.append(Resultado(ok=True, texto=RESULTADO))
    await _encargar(voz)
    voz.llm.guion.append(AVISO)

    await voz.esperar(lambda: len(_eventos_de_delegacion(voz)) == 3, timeout=6)

    alta, cambio, anuncio = _eventos_de_delegacion(voz)
    assert [e["evento"] for e in (alta, cambio, anuncio)] == ["alta", "estado", "anunciada"]
    assert alta["delegacion"] | {"inicio": None, "segundos_en_curso": None} == {
        "id": "1",
        "descripcion": "revisar los logs",
        "encargo": ENCARGO,
        "agente": "Agente falso",
        "estado": "en_curso",
        "inicio": None,
        "fin": None,
        "segundos_en_curso": None,
        "resultado": None,
        "anunciada": False,
        "arranque": alta["delegacion"]["arranque"],
    }
    assert datetime.fromisoformat(alta["delegacion"]["inicio"]).tzinfo is not None
    assert 0 <= alta["delegacion"]["segundos_en_curso"] < 1
    assert cambio["delegacion"]["estado"] == "terminada"
    assert cambio["delegacion"]["resultado"] == {"ok": True, "texto": RESULTADO}
    assert datetime.fromisoformat(cambio["delegacion"]["fin"]) >= datetime.fromisoformat(
        alta["delegacion"]["inicio"]
    )
    assert cambio["delegacion"]["anunciada"] is False
    assert anuncio["delegacion"] == cambio["delegacion"] | {"anunciada": True}


async def test_la_app_puede_pedir_las_delegaciones_del_arranque_actual_del_backend(voz):
    voz.agente.segundos = 5
    await _encargar(voz)
    await voz.esperar(lambda: _eventos_de_delegacion(voz))
    [alta] = _eventos_de_delegacion(voz)

    vista = voz.delegaciones.para_la_app()

    [delegacion] = vista["delegaciones"]
    # Igual que en el alta, salvo lo que lleva en curso, que sigue contando.
    assert delegacion | {"segundos_en_curso": None} == alta["delegacion"] | {"segundos_en_curso": None}
    assert delegacion["segundos_en_curso"] >= alta["delegacion"]["segundos_en_curso"]
    # Tras reiniciar el backend el arranque es otro: la app sabe que las que tenía se perdieron.
    assert alta["delegacion"]["arranque"] == vista["arranque"]
    otro_arranque = GestorDeDelegaciones(voz.agente).para_la_app()
    assert otro_arranque == {"arranque": otro_arranque["arranque"], "delegaciones": []}
    assert otro_arranque["arranque"] != vista["arranque"]


async def test_en_manos_libres_el_aviso_espera_a_que_el_usuario_deje_de_hablar(voz):
    await voz.mensaje_cliente("modo", {"modo": "manos_libres"})
    voz.agente.segundos = 0.5
    voz.stt.guion.append("pídele a Claude que revise los logs")
    voz.llm.guion += [_delegar(), ACUSE]
    await voz.empezar_a_hablar()
    await voz.durante(0.4)
    await voz.dejar_de_hablar()
    await voz.esperar(lambda: voz.estados[-2:] == ["hablando", "reposo"])
    voz.detector_de_turno.veredictos.append(False)  # una pausa a mitad de frase: sigue su Turno
    voz.llm.guion.append(AVISO)

    await voz.empezar_a_hablar()
    await voz.durante(2.0)
    assert _peticiones_de_aviso(voz) == []
    await voz.dejar_de_hablar()
    await voz.durante(1.5)
    assert _peticiones_de_aviso(voz) == []


def _resultado_de_la_tool(voz, nombre: str) -> dict:
    """Lo que devolvió al LLM la última llamada a la tool `nombre`, tal como lo leyó."""
    for peticion in reversed(voz.peticiones_llm):
        mensajes = peticion["messages"]
        llamadas = {
            llamada["id"]: llamada["function"]["name"]
            for m in mensajes
            for llamada in m.get("tool_calls") or []
        }
        for m in reversed(mensajes):
            if m.get("role") == "tool" and llamadas.get(m["tool_call_id"]) == nombre:
                return json.loads(m["content"])
    raise AssertionError(f"el LLM no ha recibido el resultado de {nombre}")


async def _preguntar(voz, frase: str, *respuestas):
    """Un Turno del usuario al que el LLM responde con `respuestas` (tools y texto)."""
    voz.stt.guion.append(frase)
    voz.llm.guion += list(respuestas)
    await voz.pulsar()
    await voz.soltar()


class _Reloj:
    """La hora de las Delegaciones, que el test avanza a mano."""

    def __init__(self, hora: datetime):
        self.hora = hora

    def __call__(self) -> datetime:
        return self.hora


async def test_estado_tareas_da_cada_delegacion_con_su_estado_y_su_hora_de_inicio_o_su_resultado(
    config_de_prueba,
):
    reloj = _Reloj(datetime(2026, 12, 21, 9, 41, tzinfo=timezone.utc))
    configuracion = config_de_prueba.cargar()
    agente = crear_agente_delegado(configuracion.agente_delegado)
    delegaciones = GestorDeDelegaciones(agente, ahora=reloj)
    async with Costura(configuracion, agente=agente, delegaciones=delegaciones) as voz:
        voz.agente.guion += [Resultado(ok=True, texto=RESULTADO)]
        await _encargar(voz)
        await voz.esperar(lambda: voz.tts.textos == [ACUSE])
        voz.agente.segundos = 60
        reloj.hora = reloj.hora.replace(minute=50)
        await _encargar(voz, descripcion="pasar los tests", acuse="Vale, pasa los tests.")
        await voz.esperar(lambda: voz.tts.textos[-1:] == ["Vale, pasa los tests."])
        reloj.hora = reloj.hora.replace(minute=53)

        await _preguntar(
            voz,
            "¿cómo van mis encargos?",
            LlamadaATool("estado_tareas", {}),
            "Los logs están revisados y los tests siguen en curso.",
        )
        await voz.esperar(
            lambda: voz.tts.textos[-1:] == ["Los logs están revisados y los tests siguen en curso."]
        )
    await delegaciones.cerrar()

    logs, tests = _resultado_de_la_tool(voz, "estado_tareas")["tareas"]
    assert logs == {
        "id": "1",
        "descripcion": "revisar los logs",
        "estado": "terminada",
        "resultado": RESULTADO,
    }
    assert tests == {
        "id": "2",
        "descripcion": "pasar los tests",
        "estado": "en_curso",
        "inicio": reloj.hora.replace(minute=50).astimezone().strftime("%H:%M"),
        "minutos_en_curso": 3,
    }


async def _dos_delegaciones_en_curso(voz):
    voz.agente.segundos = 60
    await _encargar(voz, descripcion="revisar los logs", acuse="Vale, reviso los logs.")
    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Vale, reviso los logs."])
    await _encargar(
        voz,
        descripcion="pasar los tests",
        encargo="Pasa los tests del repositorio.",
        acuse="Vale, paso los tests.",
    )
    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Vale, paso los tests."])


def _estados_de_las_delegaciones(voz) -> dict[str, str]:
    """El último estado que la app conoce de cada Delegación, por descripción."""
    return {
        e["delegacion"]["descripcion"]: e["delegacion"]["estado"]
        for e in _eventos_de_delegacion(voz)
    }


async def test_cancelar_tarea_por_descripcion_cancela_la_delegacion_correcta_entre_varias(voz):
    await _dos_delegaciones_en_curso(voz)

    await _preguntar(
        voz,
        "olvida lo de los logs",
        LlamadaATool("cancelar_tarea", {"tarea": "lo de los logs"}),
        "Vale, olvido lo de los logs.",
    )
    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Vale, olvido lo de los logs."])

    assert _estados_de_las_delegaciones(voz) == {
        "revisar los logs": "cancelada",
        "pasar los tests": "en_curso",
    }
    assert _resultado_de_la_tool(voz, "cancelar_tarea") == {
        "id": "1",
        "descripcion": "revisar los logs",
        "estado": "cancelada",
    }
    await voz.delegaciones.cerrar()


async def test_cancelar_tarea_por_id(voz):
    await _dos_delegaciones_en_curso(voz)

    await _preguntar(
        voz,
        "cancela la tarea dos",
        LlamadaATool("cancelar_tarea", {"tarea": "2"}),
        "Hecho, cancelada.",
    )
    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Hecho, cancelada."])

    assert _estados_de_las_delegaciones(voz) == {
        "revisar los logs": "en_curso",
        "pasar los tests": "cancelada",
    }
    await voz.delegaciones.cerrar()


async def test_si_la_descripcion_encaja_con_varias_no_cancela_ninguna(voz):
    await _dos_delegaciones_en_curso(voz)

    await _preguntar(
        voz,
        "olvida lo de Claude",
        LlamadaATool("cancelar_tarea", {"tarea": "lo de Claude"}),
        "¿Cuál de las dos?",
    )
    await voz.esperar(lambda: voz.tts.textos[-1:] == ["¿Cuál de las dos?"])

    assert set(_estados_de_las_delegaciones(voz).values()) == {"en_curso"}
    resultado = _resultado_de_la_tool(voz, "cancelar_tarea")
    assert "error" in resultado
    assert [t["descripcion"] for t in resultado["en_curso"]] == [
        "revisar los logs",
        "pasar los tests",
    ]
    await voz.delegaciones.cerrar()


async def test_dos_delegaciones_simultaneas_terminan_y_se_anuncian_por_separado(voz):
    voz.agente.segundos = 1.5
    voz.agente.guion += [
        Resultado(ok=True, texto="Hay tres errores en los logs."),
        Resultado(ok=True, texto="Todos los tests pasan."),
    ]
    await _encargar(voz, descripcion="revisar los logs", acuse="Vale, reviso los logs.")
    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Vale, reviso los logs."])
    await _encargar(
        voz,
        descripcion="pasar los tests",
        encargo="Pasa los tests del repositorio.",
        acuse="Vale, paso los tests.",
    )
    # Las dos trabajan a la vez.
    await voz.esperar(
        lambda: _estados_de_las_delegaciones(voz)
        == {"revisar los logs": "en_curso", "pasar los tests": "en_curso"}
    )
    voz.llm.guion += ["Los logs tienen tres errores.", "Los tests pasan."]

    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Los tests pasan."], timeout=8)

    logs, tests = _peticiones_de_aviso(voz)
    assert "revisar los logs" in logs["messages"][-1]["content"]
    assert "Hay tres errores en los logs." in logs["messages"][-1]["content"]
    assert "pasar los tests" in tests["messages"][-1]["content"]
    assert "Todos los tests pasan." in tests["messages"][-1]["content"]
    assert tests["messages"][-2] == {"role": "assistant", "content": "Los logs tienen tres errores."}
    assert [e["evento"] for e in _eventos_de_delegacion(voz)].count("anunciada") == 2


async def test_un_resultado_muy_largo_no_hace_que_el_aviso_ni_estado_tareas_pasen_del_contexto(voz):
    larguisimo = "En el log hay una línea de error más. " * 3000  # ~114 000 caracteres
    voz.agente.guion.append(Resultado(ok=True, texto=larguisimo))
    await _encargar(voz)
    voz.llm.guion.append(AVISO)
    await voz.esperar(lambda: voz.tts.textos[-1:] == [AVISO], timeout=6)
    await _preguntar(
        voz,
        "¿cómo va lo de los logs?",
        LlamadaATool("estado_tareas", {}),
        "Ya está: hay muchos errores.",
    )
    await voz.esperar(lambda: voz.tts.textos[-1:] == ["Ya está: hay muchos errores."])

    contexto = TOKENS_DE_CONTEXTO_POR_DEFECTO
    for peticion in voz.peticiones_llm:
        ocupado = tokens_estimados(peticion["messages"]) + tokens_estimados(peticion["tools"])
        assert ocupado + RESERVA_DE_CONTEXTO_PARA_LA_RESPUESTA <= contexto
    # El LLM lee el principio del Resultado; el texto completo llega a la app.
    [peticion] = _peticiones_de_aviso(voz)
    assert larguisimo[:200] in peticion["messages"][-1]["content"]
    [cambio] = [e for e in _eventos_de_delegacion(voz) if e["evento"] == "estado"]
    assert cambio["delegacion"]["resultado"]["texto"] == larguisimo


async def test_la_app_recibe_cuanto_lleva_en_curso_medido_con_el_reloj_del_backend(config_de_prueba):
    # La app no resta su reloj al del backend: cuenta desde lo que este le dice.
    reloj = _Reloj(datetime(2026, 12, 21, 9, 41, tzinfo=timezone.utc))
    configuracion = config_de_prueba.cargar()
    agente = crear_agente_delegado(configuracion.agente_delegado)
    delegaciones = GestorDeDelegaciones(agente, ahora=reloj)
    async with Costura(configuracion, agente=agente, delegaciones=delegaciones) as voz:
        voz.agente.segundos = 60
        await _encargar(voz)
        await voz.esperar(lambda: _eventos_de_delegacion(voz))
        reloj.hora = reloj.hora.replace(minute=44, second=30)

        [en_curso] = delegaciones.para_la_app()["delegaciones"]
    await delegaciones.cerrar()
    [cancelada] = delegaciones.para_la_app()["delegaciones"]

    [alta] = _eventos_de_delegacion(voz)
    assert alta["delegacion"]["segundos_en_curso"] == 0
    assert en_curso["segundos_en_curso"] == 210
    assert cancelada["segundos_en_curso"] is None
