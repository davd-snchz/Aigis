"""La conversación del proceso y lo que vive mientras un dispositivo está conectado.

Hay una sola conversación (`Conversacion`): su historial es del proceso, como
las Delegaciones. Cada conexión WebRTC monta su Bucle de voz sobre ese
historial, enganchado al supervisor: le avisa de la conexión y la desconexión,
reenvía al cliente sus cambios de estado y, si el supervisor deja de estar
despierto (una caída, `dormir`), da por perdido el Turno en curso.
"""

import asyncio
from dataclasses import dataclass

import pipecat.processors.frameworks.rtvi.models as RTVI
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frameworks.rtvi.frames import RTVIClientMessageFrame
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.connection import SmallWebRTCConnection
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from aigis import bucle_de_voz
from aigis.configuracion import Configuracion
from aigis.delegacion import GestorDeDelegaciones
from aigis.supervisor import CambioDeEstado, Estado, Supervisor


OTRO_DISPOSITIVO = "otro_dispositivo"
"""Tipo del `server-message` RTVI con el que se avisa al dispositivo sustituido."""

VACIAR_REPRODUCCION = "vaciar_reproduccion"
"""Tipo del `server-message` RTVI con el que la tecla global calla la voz en el cliente.

Pulsar en la app calla en local antes de avisar al servidor; con la tecla, el
cliente no se entera del gesto y hay que pedírselo.
"""


@dataclass
class DispositivoActivo:
    """El dispositivo desde el que se habla ahora: su conexión y su Bucle de voz."""

    conexion: SmallWebRTCConnection
    bucle: bucle_de_voz.BucleDeVoz
    """Para actuar sobre la pipeline del Dispositivo activo (p. ej. la tecla global)."""


class Conversacion:
    """La única conversación del backend y su Dispositivo activo.

    Una conexión nueva sustituye a la anterior en vez de rechazarla: pasa a ser
    el Dispositivo activo, con el mismo historial y las mismas Delegaciones, y
    el anterior recibe el aviso `OTRO_DISPOSITIVO` y se desconecta.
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
        self._activo: DispositivoActivo | None = None

    @property
    def dispositivo_activo(self) -> DispositivoActivo | None:
        """El Dispositivo activo, o `None` si no hay ningún dispositivo conectado."""
        return self._activo

    async def pulsar(self) -> bool:
        """La tecla global: pulsar en el Dispositivo activo, como si lo hiciera la app.

        El cliente vacía su reproducción, como al pulsar en la app. Sin
        Dispositivo activo no hace nada (ni Despierta) y devuelve `False`.
        """
        if (activo := self._activo) is not None:
            await activo.bucle.worker.rtvi.send_server_message({"tipo": VACIAR_REPRODUCCION})
        return await self._tecla(bucle_de_voz.PULSAR)

    async def soltar(self) -> bool:
        """La tecla global: soltar en el Dispositivo activo. Sin él, no hace nada."""
        return await self._tecla(bucle_de_voz.SOLTAR)

    async def _tecla(self, tipo: str) -> bool:
        if (activo := self._activo) is None:
            return False
        await activo.bucle.worker.queue_frame(RTVIClientMessageFrame(msg_id="tecla", type=tipo))
        return True

    async def atender(self, conexion: SmallWebRTCConnection) -> None:
        """Corre mientras dure la conexión: su dispositivo es el Dispositivo activo."""
        bucle = self._montar(conexion)
        anterior, self._activo = self._activo, DispositivoActivo(conexion, bucle)
        if anterior is not None:
            await _ceder(anterior)
        try:
            runner = WorkerRunner(handle_sigint=False)
            await runner.add_workers(bucle.worker)
            await runner.run()
        finally:
            if self._activo is not None and self._activo.conexion is conexion:
                self._activo = None

    def _montar(self, conexion: SmallWebRTCConnection) -> bucle_de_voz.BucleDeVoz:
        supervisor = self._supervisor
        transporte = SmallWebRTCTransport(
            webrtc_connection=conexion,
            params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
        )

        async def pulsar_sin_voz():
            # Pulsar estando Dormido (tras `dormir`) Despierta; despertando, no hace nada.
            if supervisor.estado is Estado.DORMIDO:
                worker.create_task(supervisor.despertar())

        bucle = bucle_de_voz.montar_bucle_de_voz(
            self._configuracion,
            transporte,
            delegaciones=self._delegaciones,
            contexto=self.contexto,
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
            # Las Delegaciones son del proceso: el dispositivo que llega las ve todas.
            for mensaje in self._delegaciones.mensajes_hasta_ahora():
                await worker.rtvi.send_server_message(mensaje)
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

        return bucle


async def _ceder(anterior: DispositivoActivo) -> None:
    """Otro dispositivo ha tomado la conversación: se avisa al anterior y se le desconecta.

    El aviso va directo por el data channel, no por la pipeline, para que salga
    antes de cerrar la conexión.
    """
    aviso = RTVI.ServerMessage(data={"tipo": OTRO_DISPOSITIVO})
    anterior.conexion.send_app_message(aviso.model_dump(exclude_none=True))
    await anterior.conexion.disconnect()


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
