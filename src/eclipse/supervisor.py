"""Model server supervisor: Asleep, waking, awake and Fault."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum

import httpx

from eclipse import model_servers, thresholds
from eclipse.config import Config, ServerPort, TtsQwentts

Wait = Callable[[float], Awaitable[None]]
"""How the supervisor waits in its timers. In production, `asyncio.sleep`."""


class State(StrEnum):
    ASLEEP = "dormido"
    WAKING = "despertando"
    AWAKE = "despierto"
    FAULT = "averia"


@dataclass(frozen=True)
class StateChange:
    state: State
    reason: str | None = None
    """Why it is in Fault; in the other states, `None`."""


OnStateChange = Callable[[StateChange], None]


class Supervisor:
    """Launches, watches and unloads the model servers.

    Interface for the rest of the backend:
    - `device_connected()` / `device_disconnected()`: called by the WebRTC
      connection when it starts and ends;
    - `wake()` / `sleep()`: pressing while Asleep, and the endpoint or the `sleep` CLI;
    - `retry()`: the retry endpoint after a Fault (reconnecting also gets out of it);
    - `subscribe(callback)`: every state change, to forward it over RTVI;
    - `accepts_voice`: the Voice loop drops the voice while it is false;
    - `server_crashed(port, reason)`: an adapter timed out (it counts as a crash);
    - `close()`: when the backend stops, unloads everything.
    """

    def __init__(
        self,
        config: Config,
        *,
        wait: Wait = asyncio.sleep,
        now: Callable[[], float] = time.monotonic,
    ):
        self._config = config
        self._wait = wait
        self._now = now
        self._change = StateChange(State.ASLEEP)
        self._subscribers: list[OnStateChange] = []
        self._processes: dict[ServerPort, model_servers.Process] = {}
        self._watchers: list[asyncio.Task] = []
        self._ready: dict[ServerPort, bool] = {}
        self._voice_pending = False
        self._ready_changed = asyncio.Event()
        self._crash_reasons: dict[ServerPort, str] = {}
        self._crashes: list[float] = []
        """When a server crashed, within the window."""
        self._connected = 0
        self._timer: asyncio.Task | None = None
        self._waking: asyncio.Task | None = None
        self._fault: asyncio.Task | None = None
        self._transition = asyncio.Lock()

    @property
    def state(self) -> State:
        return self._change.state

    @property
    def change(self) -> StateChange:
        """The last state change: the current state and its reason."""
        return self._change

    def subscribe(self, on_change: OnStateChange) -> Callable[[], None]:
        """Calls `on_change` on every state change. Returns how to unsubscribe."""
        self._subscribers.append(on_change)
        return lambda: self._subscribers.remove(on_change)

    def _set(self, state: State, reason: str | None = None) -> None:
        if self._change == (change := StateChange(state, reason)):
            return
        self._change = change
        for on_change in list(self._subscribers):
            on_change(change)

    @property
    def accepts_voice(self) -> bool:
        return self.state is State.AWAKE

    def device_connected(self) -> None:
        """A device becomes the Active device. If Asleep, it Wakes."""
        self._connected += 1
        self._cancel_timer()
        if self.state is not State.AWAKE:
            self._start_waking()

    def retry(self) -> None:
        """The retry button: in Fault, it Wakes again."""
        if self.state is State.FAULT:
            self._start_waking()

    def _start_waking(self) -> None:
        if self._waking is None:
            self._waking = asyncio.create_task(self.wake())
            self._waking.add_done_callback(self._on_waking_done)

    def _on_waking_done(self, _task: asyncio.Task) -> None:
        self._waking = None

    def device_disconnected(self) -> None:
        """The Active device leaves: if no other arrives in 10 minutes, it goes to Sleep."""
        self._connected = max(0, self._connected - 1)
        if self._connected == 0:
            self._cancel_timer()
            self._timer = asyncio.create_task(self._sleep_on_inactivity())

    async def _sleep_on_inactivity(self) -> None:
        await self._wait(thresholds.INACTIVITY_BEFORE_SLEEP_S)
        self._timer = None
        await self.sleep()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    async def wake(self) -> None:
        """Launches the servers, waits for them to be ready and registers the voice.

        Wake and Sleep don't overlap: if an unload is under way, it waits for it
        to finish and then Wakes.
        """
        async with self._transition:
            if self.state is State.AWAKE or self._watchers:
                return
            self._set(State.WAKING)
            self._crashes = []
            self._voice_pending = isinstance(self._config.tts, TtsQwentts)
            launches = model_servers.launches(self._config)
            self._ready = {l.name: False for l in launches}
            self._watchers = [asyncio.create_task(self._watch(l)) for l in launches]
            self._watchers.append(asyncio.create_task(self._finish_waking()))
            self._ready_changed.set()
        while self.state is State.WAKING:
            await self._wait_for_change()

    async def _wait_for_change(self) -> None:
        change = asyncio.get_running_loop().create_future()
        unsubscribe = self.subscribe(lambda _c: change.done() or change.set_result(None))
        try:
            await change
        finally:
            unsubscribe()

    async def _watch(self, launch: model_servers.Launch) -> None:
        """Looks after a server: launches it, waits for it to be ready and relaunches it if it crashes."""
        name = launch.name
        while True:
            process = await model_servers.Process.start(launch)
            self._processes[name] = process
            ended = asyncio.ensure_future(process.wait_exit())
            ready = asyncio.ensure_future(process.wait_ready())
            try:
                await asyncio.wait(
                    {ended, ready},
                    timeout=thresholds.READY_TIMEOUT_S,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not ended.done() and not ready.done():
                    # Hung while loading: nobody else would kill it, since it doesn't accept voice yet.
                    self._crash_reasons[name] = (
                        f"el servidor del {name} no ha estado listo en "
                        f"{thresholds.READY_TIMEOUT_S:g} s"
                    )
                    process.kill()
                elif not ended.done():
                    self._mark_ready(name, True)
                await ended
            finally:
                ready.cancel()
                ended.cancel()
            self._mark_ready(name, False)
            if name is ServerPort.TTS:
                self._voice_pending = isinstance(self._config.tts, TtsQwentts)
            reason = self._crash_reasons.pop(name, None) or (
                f"el servidor del {name} ha terminado con el código {ended.result()}"
            )
            if not self._count_crash():
                # Outside the watchers: the Fault cancels all of them.
                self._fault = asyncio.create_task(self._enter_fault(reason))
                return
            self._set(State.WAKING)
            await self._wait(thresholds.RESTART_BACKOFF_S * 2 ** (len(self._crashes) - 1))

    def _count_crash(self) -> bool:
        """Records a crash. False if it leads to the Fault."""
        now = self._now()
        self._crashes = [t for t in self._crashes if now - t < thresholds.CRASH_WINDOW_S]
        self._crashes.append(now)
        return len(self._crashes) < thresholds.CRASHES_BEFORE_FAULT

    async def _enter_fault(self, reason: str) -> None:
        """Too many crashes: unloads the servers and stays in Fault."""
        async with self._transition:
            if self.state not in (State.WAKING, State.AWAKE):
                return
            n, minutes = thresholds.CRASHES_BEFORE_FAULT, thresholds.CRASH_WINDOW_S // 60
            self._set(State.FAULT, f"{n} caídas en {minutes} minutos; la última, {reason}")
            await self._unload()

    def server_crashed(self, port: ServerPort, reason: str) -> None:
        """The adapter of `port` timed out.

        It counts as a crash: the server is killed (it may be hung) and restarted
        as if it had exited on its own. If it is already down or there is no
        server to watch (Asleep, Fault or `type = "fake"`), it does nothing.
        """
        process = self._processes.get(port)
        if process is None or process.exited or not self._ready.get(port):
            return
        self._crash_reasons[port] = reason
        process.kill()

    def _mark_ready(self, name: ServerPort, ready: bool) -> None:
        self._ready[name] = ready
        self._ready_changed.set()

    async def _finish_waking(self) -> None:
        """When all are ready, registers the voice if needed and goes awake."""
        while True:
            await self._ready_changed.wait()
            self._ready_changed.clear()
            if not all(self._ready.values()) or self.state is not State.WAKING:
                continue
            if self._voice_pending and isinstance(tts := self._config.tts, TtsQwentts):
                # If the TTS crashes meanwhile, its watcher marks it again.
                self._voice_pending = False
                try:
                    await model_servers.register_voice(tts, self._config.persona)
                except httpx.HTTPError as error:
                    self._voice_pending = True
                    self.server_crashed(ServerPort.TTS, f"no se pudo registrar la voz: {error!r}")
                    continue
                if not all(self._ready.values()):
                    continue
            self._set(State.AWAKE)

    async def close(self) -> None:
        """When the backend stops: no timers and no model servers."""
        self._cancel_timer()
        await self.sleep()

    async def sleep(self) -> None:
        """Unloads the model servers, whether or not there is an Active device."""
        if self._waking is not None:
            self._waking.cancel()
        async with self._transition:
            self._set(State.ASLEEP)
            await self._unload()

    async def _unload(self) -> None:
        watchers, self._watchers = self._watchers, []
        for watcher in watchers:
            watcher.cancel()
        await asyncio.gather(*watchers, return_exceptions=True)
        processes, self._processes = list(self._processes.values()), {}
        await asyncio.gather(*(p.stop(self._wait) for p in processes))
