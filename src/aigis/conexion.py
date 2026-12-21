"""La conversación del proceso y lo que vive mientras un dispositivo está conectado.

Hay una sola conversación (`Conversacion`): su historial es del proceso, como
las Delegaciones. Cada conexión WebRTC monta su Bucle de voz sobre ese
historial, enganchado al supervisor: le avisa de la conexión y la desconexión,
reenvía al cliente sus cambios de estado y, si el supervisor deja de estar
despierto (una caída, `dormir`), da por perdido el Turno en curso.
"""

import asyncio

from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from aigis import bucle_de_voz
from aigis.configuracion import Configuracion
from aigis.delegacion import GestorDeDelegaciones
from aigis.supervisor import CambioDeEstado, Estado, Supervisor


class Conversacion:
    """La única conversación del backend y su Dispositivo activo.

    Una conexión nueva sustituye a la anterior y sigue con el mismo historial.
    """

    def __init__(
        self,
        supervisor: Supervisor,
        configuracion: Configuracion,
        delegaciones: GestorDeDelegaciones,
    ):
        self._supervisor = supervisor
        self._configuracion = configuracion
        self._delegaciones = delegaciones
        self.contexto = LLMContext()
        """El historial: sobrevive a las conexiones."""

    async def atender(self, conexion: SmallWebRTCConnection) -> None:
        """Corre mientras dure la conexión: su dispositivo es el Dispositivo activo."""
        await atender(
            conexion, self._supervisor, self._configuracion, self._delegaciones, self.contexto
        )


async def atender(
    conexion: SmallWebRTCConnection,
    supervisor: Supervisor,
    configuracion: Configuracion,
    delegaciones: GestorDeDelegaciones,
    contexto: LLMContext | None = None,
) -> None:
    """Corre mientras dure la conexión."""
    transporte = SmallWebRTCTransport(
        webrtc_connection=conexion,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )

    async def pulsar_sin_voz():
        # Pulsar estando Dormido (tras `dormir`) Despierta; despertando, no hace nada.
        if supervisor.estado is Estado.DORMIDO:
            worker.create_task(supervisor.despertar())

    bucle = bucle_de_voz.montar_bucle_de_voz(
        configuracion,
        transporte,
        delegaciones=delegaciones,
        contexto=contexto,
        acepta_voz=lambda: supervisor.acepta_voz,
        al_pulsar_sin_voz=pulsar_sin_voz,
        al_caer=supervisor.servidor_caido,
    )
    worker = bucle.worker

    cambios: asyncio.Queue[CambioDeEstado] = asyncio.Queue()
    darse_de_baja = None
    reenvio: asyncio.Task | None = None

    async def reenviar_cambios():
        anterior = supervisor.cambio.estado
        while True:
            cambio = await cambios.get()
            if anterior is Estado.DESPIERTO and cambio.estado is not Estado.DESPIERTO:
                await bucle.perder_turno()
            anterior = cambio.estado
            await worker.rtvi.send_server_message(mensaje_de_estado(cambio))

    @transporte.event_handler("on_client_connected")
    async def _conectado(_transporte, _cliente):
        nonlocal darse_de_baja, reenvio
        cambios.put_nowait(supervisor.cambio)
        darse_de_baja = supervisor.suscribir(cambios.put_nowait)
        reenvio = worker.create_task(reenviar_cambios())
        supervisor.dispositivo_conectado()

    @transporte.event_handler("on_client_disconnected")
    async def _desconectado(_transporte, _cliente):
        if darse_de_baja:
            darse_de_baja()
        if reenvio:
            await worker.cancel_task(reenvio)
        supervisor.dispositivo_desconectado()
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    await runner.run()


def mensaje_de_estado(cambio: CambioDeEstado) -> dict:
    """El estado del supervisor con la misma forma que los del Bucle de voz.

    Despierto se anuncia como Reposo: al terminar de Despertar nadie tiene la
    palabra, y desde ahí el Bucle de voz cuenta si escucha, piensa o habla.
    """
    estado = "reposo" if cambio.estado is Estado.DESPIERTO else cambio.estado.value
    mensaje = bucle_de_voz.mensaje_de_estado(estado)
    if cambio.motivo is not None:
        mensaje["motivo"] = cambio.motivo
    return mensaje
