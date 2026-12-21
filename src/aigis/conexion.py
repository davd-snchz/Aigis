"""Lo que vive mientras un dispositivo está conectado por WebRTC.

De momento es una pipeline mínima (transporte de entrada y de salida con RTVI)
que avisa al supervisor de la conexión y la desconexión. El Bucle de voz
ocupará su sitio.
"""

import asyncio

from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from aigis import bucle_de_voz
from aigis.supervisor import CambioDeEstado, Estado, Supervisor


async def atender(conexion: SmallWebRTCConnection, supervisor: Supervisor) -> None:
    """Corre mientras dure la conexión."""
    transporte = SmallWebRTCTransport(
        webrtc_connection=conexion,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    worker = PipelineWorker(
        Pipeline([transporte.input(), transporte.output()]), idle_timeout_secs=None
    )

    cambios: asyncio.Queue[CambioDeEstado] = asyncio.Queue()
    darse_de_baja = None

    async def reenviar_cambios():
        while True:
            cambio = await cambios.get()
            await worker.rtvi.send_server_message(mensaje_de_estado(cambio))

    @transporte.event_handler("on_client_connected")
    async def _conectado(_transporte, _cliente):
        nonlocal darse_de_baja
        cambios.put_nowait(supervisor.cambio)
        darse_de_baja = supervisor.suscribir(cambios.put_nowait)
        worker.create_task(reenviar_cambios())
        supervisor.dispositivo_conectado()

    @transporte.event_handler("on_client_disconnected")
    async def _desconectado(_transporte, _cliente):
        if darse_de_baja:
            darse_de_baja()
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
