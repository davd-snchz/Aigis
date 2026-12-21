"""Lo que vive mientras un dispositivo está conectado por WebRTC.

De momento es una pipeline mínima (transporte de entrada y de salida con RTVI)
que avisa al supervisor de la conexión y la desconexión. El Bucle de voz
ocupará su sitio.
"""

from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineWorker
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from aigis.supervisor import Supervisor


async def atender(conexion: SmallWebRTCConnection, supervisor: Supervisor) -> None:
    """Corre mientras dure la conexión."""
    transporte = SmallWebRTCTransport(
        webrtc_connection=conexion,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )
    worker = PipelineWorker(
        Pipeline([transporte.input(), transporte.output()]), idle_timeout_secs=None
    )

    @transporte.event_handler("on_client_connected")
    async def _conectado(_transporte, _cliente):
        supervisor.dispositivo_conectado()

    @transporte.event_handler("on_client_disconnected")
    async def _desconectado(_transporte, _cliente):
        supervisor.dispositivo_desconectado()
        await worker.cancel()

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    await runner.run()
