"""The process's conversation and what lives while a device is connected.

There is a single conversation (`Conversation`): its history belongs to the
process, like the Delegations. Each WebRTC connection builds its Voice loop on
that history, hooked to the supervisor: it tells it about the connection and
the disconnection, forwards its state changes to the client and, if the
supervisor stops being awake (a crash, `sleep`), gives the Turn in progress up
as lost.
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

from eclipse import protocol, voice_loop
from eclipse.config import Config
from eclipse.delegation import DelegationManager
from eclipse.supervisor import State, StateChange, Supervisor


@dataclass
class ActiveDevice:
    """The device being spoken from now: its connection and its Voice loop."""

    connection: SmallWebRTCConnection
    loop: voice_loop.VoiceLoop
    """To act on the Active device's pipeline (e.g. the global key)."""


class Conversation:
    """The backend's only conversation and its Active device.

    A new connection replaces the previous one instead of being rejected: it
    becomes the Active device, with the same history and the same Delegations,
    and the previous one gets the `protocol.other_device_message` notice and is
    disconnected.
    """

    def __init__(
        self,
        supervisor: Supervisor,
        config: Config,
        delegations: DelegationManager,
    ):
        self._supervisor = supervisor
        self._config = config
        self._delegations = delegations
        self.context = LLMContext()
        """The history: it outlives the connections."""
        self._active: ActiveDevice | None = None

    @property
    def active_device(self) -> ActiveDevice | None:
        """The Active device, or `None` if no device is connected."""
        return self._active

    async def press(self) -> bool:
        """The global key: press on the Active device, as if the app did it.

        The client flushes its playback, as when pressing in the app. Without an
        Active device it does nothing (nor does it Wake) and returns `False`.
        """
        if (active := self._active) is not None:
            await active.loop.send_to_client(protocol.flush_playback_message())
        return await self._key(protocol.PRESS)

    async def release(self) -> bool:
        """The global key: release on the Active device. Without one, it does nothing."""
        return await self._key(protocol.RELEASE)

    async def _key(self, message_type: str) -> bool:
        if (active := self._active) is None:
            return False
        await active.loop.queue_frame(RTVIClientMessageFrame(msg_id="key", type=message_type))
        return True

    async def serve(self, connection: SmallWebRTCConnection) -> None:
        """Runs as long as the connection lasts: its device is the Active device."""
        loop = self._build(connection)
        previous, self._active = self._active, ActiveDevice(connection, loop)
        if previous is not None:
            await _hand_over(previous)
        try:
            runner = WorkerRunner(handle_sigint=False)
            await runner.add_workers(loop.worker)
            await runner.run()
        finally:
            if self._active is not None and self._active.connection is connection:
                self._active = None

    def _build(self, connection: SmallWebRTCConnection) -> voice_loop.VoiceLoop:
        supervisor = self._supervisor
        transport = SmallWebRTCTransport(
            webrtc_connection=connection,
            params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
        )

        async def press_without_voice():
            # Pressing while Asleep (after `sleep`) Wakes; while waking, it does nothing.
            if supervisor.state is State.ASLEEP:
                worker.create_task(supervisor.wake())

        loop = voice_loop.build_voice_loop(
            self._config,
            transport,
            delegations=self._delegations,
            context=self.context,
            accepts_voice=lambda: supervisor.accepts_voice,
            on_press_without_voice=press_without_voice,
            on_crash=supervisor.server_crashed,
        )
        worker = loop.worker

        changes: asyncio.Queue[StateChange] = asyncio.Queue()
        unsubscribe = None
        forwarder: asyncio.Task | None = None

        async def forward_changes():
            previous = supervisor.change.state
            while True:
                change = await changes.get()
                if previous is State.AWAKE and change.state is not State.AWAKE:
                    await loop.lose_turn()
                previous = change.state
                await loop.send_to_client(state_message(change))

        @transport.event_handler("on_client_connected")
        async def _connected(_transport, _client):
            nonlocal unsubscribe, forwarder
            changes.put_nowait(supervisor.change)
            # The Delegations belong to the process: the arriving device sees them all.
            for message in self._delegations.messages_so_far():
                await loop.send_to_client(message)
            unsubscribe = supervisor.subscribe(changes.put_nowait)
            forwarder = worker.create_task(forward_changes())
            supervisor.device_connected()

        @transport.event_handler("on_client_disconnected")
        async def _disconnected(_transport, _client):
            if unsubscribe:
                unsubscribe()
            if forwarder:
                await worker.cancel_task(forwarder)
            supervisor.device_disconnected()
            await worker.cancel()

        return loop


async def _hand_over(previous: ActiveDevice) -> None:
    """Another device has taken the conversation: the previous one is told and disconnected.

    The notice goes straight over the data channel, not through the pipeline, so
    that it leaves before the connection closes.
    """
    notice = RTVI.ServerMessage(data=protocol.other_device_message())
    previous.connection.send_app_message(notice.model_dump(exclude_none=True))
    await previous.connection.disconnect()


def state_message(change: StateChange) -> dict:
    """The supervisor's state with the same shape as the Voice loop's.

    Awake is announced as Idle: when Waking finishes nobody has the floor, and
    from there the Voice loop tells whether it is listening, thinking or speaking.
    """
    state = protocol.Activity.IDLE if change.state is State.AWAKE else change.state
    return protocol.state_message(state, change.reason)
