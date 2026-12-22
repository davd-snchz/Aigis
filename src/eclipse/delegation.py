"""The Delegation: the Delegated agent port and the Delegation manager.

The manager is a deep module. Outwards it has only two faces:

- the LLM tools (`install`), with which the assistant delegates work;
- the `Announcer`, a Voice loop processor that sends the app the Delegations'
  events (`protocol.delegation_message`) and, at each Idle, says a notice from
  the inbox.

Inside it runs the jobs: asyncio tasks that live in the process, outside the
pipeline and the connection. An Interruption doesn't cancel them, they carry on
with the assistant Asleep and their notices wait for an Active device.
"""

import asyncio
import itertools
import re
import unicodedata
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, assert_never

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMMessagesAppendFrame,
    StartFrame,
)
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.services.llm_service import FunctionCallParams, LLMService

from eclipse import config as cfg
from eclipse.protocol import (
    ANNOUNCED,
    CREATED,
    STATE_CHANGED,
    Activity,
    delegation_message,
    state_of_message,
)
from eclipse.thresholds import IDLE_BEFORE_NOTICE_S, RESULT_CHARS_FOR_LLM

IDLE_POLL_S = 0.1
"""How often the Announcer checks whether it has had enough Idle to say a notice.

It is the precision with which `IDLE_BEFORE_NOTICE_S` is met.
"""


@dataclass(frozen=True)
class Result:
    """What the Delegated agent returns: whether it finished well and the full text for the app.

    If it failed, `text` says why.
    """

    ok: bool
    text: str


class DelegatedAgent(Protocol):
    """The Delegated agent port.

    It receives a brief and returns its Result, without asking anything or
    reporting progress halfway. It is cancelled by cancelling the asyncio task.
    """

    name: str
    """How the app sees it in each Delegation («Claude»)."""

    async def run(self, brief: str) -> Result: ...


def create_delegated_agent(agent: cfg.DelegatedAgent) -> DelegatedAgent:
    """The Delegated agent adapter for its `type`."""
    match agent:
        case cfg.Fake():
            from eclipse.adapters.fakes import FakeDelegatedAgent

            return FakeDelegatedAgent()
        case cfg.ClaudeAgent():
            from eclipse.adapters.claude import ClaudeAgent

            return ClaudeAgent(agent)
    assert_never(agent)


class DelegationState(StrEnum):
    """The state of a Delegation, in the style of MCP Tasks."""

    IN_PROGRESS = "en_curso"
    COMPLETED = "terminada"
    FAILED = "fallida"
    CANCELLED = "cancelada"


@dataclass
class Delegation:
    id: str
    description: str
    """Short, for the app and for the user to refer to it."""
    brief: str
    """As it is passed to the Delegated agent: it stands on its own."""
    start: datetime
    agent: str = ""
    """The name of the Delegated agent running it."""
    state: DelegationState = DelegationState.IN_PROGRESS
    end: datetime | None = None
    result: Result | None = None
    announced: bool = False
    """Its notice already left the inbox (even if it was then interrupted)."""
    boot: str = ""
    """The backend boot running it: if the app sees another, it knows this one was lost."""

    def to_dict(self, now: datetime) -> dict:
        """As the app sees it at instant `now` (of the backend's clock).

        `segundos_en_curso` is how long it has been working: the app counts from
        there with its own clock, without subtracting timestamps of two machines.
        If it is no longer in progress, `None`.
        """
        in_progress = (
            (now - self.start).total_seconds()
            if self.state is DelegationState.IN_PROGRESS
            else None
        )
        return {
            "id": self.id,
            "descripcion": self.description,
            "encargo": self.brief,
            "agente": self.agent,
            "estado": self.state.value,
            "inicio": self.start.isoformat(),
            "fin": self.end.isoformat() if self.end else None,
            "segundos_en_curso": in_progress,
            "resultado": (
                {"ok": self.result.ok, "texto": self.result.text} if self.result else None
            ),
            "anunciada": self.announced,
            "arranque": self.boot,
        }


DELEGATE_TASK = FunctionSchema(
    name="delegar_tarea",
    description=(
        "Encarga una tarea pesada a Claude, un agente más capaz que trabaja mientras seguís"
        " hablando. Devuelve enseguida; el resultado se anuncia más tarde."
    ),
    properties={
        "descripcion": {
            "type": "string",
            "description": "Descripción corta de la tarea, de tres a seis palabras.",
        },
        "encargo": {
            "type": "string",
            "description": "La tarea completa, con todo el contexto que Claude necesita.",
        },
    },
    required=["descripcion", "encargo"],
)

TASK_STATUS = FunctionSchema(
    name="estado_tareas",
    description=(
        "Dice cómo van las tareas encargadas a Claude: las que siguen en curso y desde cuándo,"
        " y las que han terminado o fallado, con su resultado."
    ),
    properties={},
    required=[],
)

CANCEL_TASK = FunctionSchema(
    name="cancelar_tarea",
    description=(
        "Cancela una tarea encargada a Claude que sigue en curso. Úsala solo si el usuario lo"
        " pide explícitamente."
    ),
    properties={
        "tarea": {
            "type": "string",
            "description": "La descripción de la tarea, tal como la dijo el usuario, o su id.",
        },
    },
    required=["tarea"],
)


class DelegationManager:
    """Runs the process's Delegations. One per backend, not per connection."""

    def __init__(
        self,
        agent: DelegatedAgent,
        *,
        now: Callable[[], datetime] | None = None,
    ):
        self._agent = agent
        self._agent_name = agent.name
        self._boot = uuid.uuid4().hex
        """This backend boot: Delegations don't survive a restart."""
        self._now = now or (lambda: datetime.now().astimezone())
        self._ids = itertools.count(1)
        self._delegations: dict[str, Delegation] = {}
        self._jobs: dict[str, asyncio.Task] = {}
        """The jobs in progress, by their Delegation's id."""
        self._inbox: deque[Delegation] = deque()
        """The notices waiting to be announced, in order of arrival."""
        self._subscribers: list[Callable[[dict], None]] = []

    def install(self, llm: LLMService, context: LLMContext) -> None:
        """Offers the LLM the Delegation tools."""
        context.set_tools(ToolsSchema(standard_tools=[DELEGATE_TASK, TASK_STATUS, CANCEL_TASK]))
        llm.register_function(DELEGATE_TASK.name, self._delegate_task)
        llm.register_function(TASK_STATUS.name, self._task_status)
        llm.register_function(CANCEL_TASK.name, self._cancel_task)

    def announcer(self, accepts_voice: Callable[[], bool]) -> "Announcer":
        """The processor that announces the notices in a connection's Voice loop.

        It goes right after the processor that sends the assistant's state to the client.
        `accepts_voice` says whether the assistant can speak (it is neither Asleep nor waking).
        """
        return Announcer(self, accepts_voice)

    def for_the_app(self) -> dict:
        """The Delegations of this backend boot, as the app sees them."""
        return {
            "arranque": self._boot,
            "delegaciones": [d.to_dict(self._now()) for d in self._delegations.values()],
        }

    def subscribe(self, on_event: Callable[[dict], None]) -> Callable[[], None]:
        """Calls `on_event(message)` with each Delegation event. Returns how to unsubscribe."""
        self._subscribers.append(on_event)
        return lambda: self._subscribers.remove(on_event)

    def messages_so_far(self) -> list[dict]:
        """The events that have brought each Delegation to how it is now, in order.

        For a device that has just connected: with them it sees the Delegations
        as if it had been connected from the start. Each one carries the
        Delegation as it is now.
        """
        messages, now = [], self._now()
        for delegation in self._delegations.values():
            as_is = delegation.to_dict(now)
            messages.append(delegation_message(CREATED, as_is))
            if delegation.state is not DelegationState.IN_PROGRESS:
                messages.append(delegation_message(STATE_CHANGED, as_is))
            if delegation.announced:
                messages.append(delegation_message(ANNOUNCED, as_is))
        return messages

    def _notify(self, event: str, delegation: Delegation) -> None:
        message = delegation_message(event, delegation.to_dict(self._now()))
        for on_event in list(self._subscribers):
            on_event(message)

    async def close(self) -> None:
        """Cancels the jobs in progress (when the backend stops)."""
        jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    async def _delegate_task(self, params: FunctionCallParams) -> None:
        delegation = self._delegate(
            description=str(params.arguments.get("descripcion", "")),
            brief=str(params.arguments.get("encargo", "")),
        )
        await params.result_callback({"id": delegation.id, "estado": delegation.state})

    async def _task_status(self, params: FunctionCallParams) -> None:
        await params.result_callback(
            {"tareas": [self._for_the_llm(d) for d in self._delegations.values()]}
        )

    def _for_the_llm(self, delegation: Delegation) -> dict:
        """A Delegation as the LLM reads it to answer «how is … going?»."""
        task = {
            "id": delegation.id,
            "descripcion": delegation.description,
            "estado": delegation.state.value,
        }
        if delegation.state is DelegationState.IN_PROGRESS:
            task["inicio"] = delegation.start.astimezone().strftime("%H:%M")
            task["minutos_en_curso"] = int((self._now() - delegation.start).total_seconds() // 60)
        elif delegation.result:
            task["resultado"] = _for_the_llm_to_read(delegation.result.text)
        return task

    async def _cancel_task(self, params: FunctionCallParams) -> None:
        task = str(params.arguments.get("tarea", ""))
        delegation = self._find_in_progress(task)
        if delegation is None:
            in_progress = [self._for_the_llm(d) for d in self._in_progress()]
            await params.result_callback(
                {"error": f"Ninguna tarea en curso encaja con «{task}».", "en_curso": in_progress}
            )
            return
        job = self._jobs[delegation.id]
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        await params.result_callback(
            {"id": delegation.id, "descripcion": delegation.description, "estado": delegation.state}
        )

    def _in_progress(self) -> list[Delegation]:
        return [
            d
            for d in self._delegations.values()
            if d.state is DelegationState.IN_PROGRESS and d.id in self._jobs
        ]

    def _find_in_progress(self, task: str) -> Delegation | None:
        """The Delegation in progress that `task` refers to: its id or words of its description.

        If two match equally well, it picks neither: cancelling the wrong one can't be undone.
        """
        in_progress = self._in_progress()
        if by_id := [d for d in in_progress if d.id == task.strip()]:
            return by_id[0]
        wanted = _meaningful_words(task)
        matches = {d.id: len(wanted & _meaningful_words(d.description)) for d in in_progress}
        best = max(matches.values(), default=0)
        candidates = [d for d in in_progress if best and matches[d.id] == best]
        return candidates[0] if len(candidates) == 1 else None

    def _delegate(self, *, description: str, brief: str) -> Delegation:
        delegation = Delegation(
            id=str(next(self._ids)),
            description=description,
            brief=brief,
            start=self._now(),
            agent=self._agent_name,
            boot=self._boot,
        )
        self._delegations[delegation.id] = delegation
        # A task of its own, not of the pipeline: neither the Interruption nor the disconnection cancels it.
        job = asyncio.create_task(self._work(delegation))
        self._jobs[delegation.id] = job
        job.add_done_callback(lambda _: self._jobs.pop(delegation.id, None))
        logger.info(f"Delegación {delegation.id} ({description}): {brief}")
        self._notify(CREATED, delegation)
        return delegation

    async def _work(self, delegation: Delegation) -> None:
        try:
            result = await self._agent.run(delegation.brief)
        except asyncio.CancelledError:
            delegation.state, delegation.end = DelegationState.CANCELLED, self._now()
            self._notify(STATE_CHANGED, delegation)
            raise
        except Exception as error:  # the Delegated agent must not bring the backend down
            logger.exception(f"Delegación {delegation.id}: el Agente delegado ha fallado")
            result = Result(ok=False, text=str(error) or type(error).__name__)
        delegation.result = result
        delegation.state = DelegationState.COMPLETED if result.ok else DelegationState.FAILED
        delegation.end = self._now()
        logger.info(f"Delegación {delegation.id}: {delegation.state}")
        self._notify(STATE_CHANGED, delegation)
        self._inbox.append(delegation)

    def pop_notice(self) -> Delegation | None:
        """Takes the oldest notice out of the inbox: from now on it counts as delivered.

        The `Announcer` calls it at each Idle; `None` if the inbox is empty.
        """
        if not self._inbox:
            return None
        delegation = self._inbox.popleft()
        delegation.announced = True
        self._notify(ANNOUNCED, delegation)
        return delegation


def _meaningful_words(text: str) -> set[str]:
    """The words of a text, without case or accents and without the stop words («lo de los»)."""
    plain = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return set(re.findall(r"\w+", plain)) - _STOP_WORDS


_STOP_WORDS = set(
    "a al con de del el en esa ese eso esta este esto la las lo los mi mis para por que su sus"
    " tarea tareas tu tus un una unos unas y".split()
)
"""Spanish stop words: the user names the tasks out loud, in Spanish."""


TRIMMED = " […recortado: el resto está en la app]"


def _for_the_llm_to_read(text: str) -> str:
    """The Result as the LLM reads it: only the beginning, if it is long.

    A long Result wouldn't fit in the context, and Context trimming never
    drops the most recent Turn, which is precisely the one carrying it.
    """
    if len(text) <= RESULT_CHARS_FOR_LLM:
        return text
    return text[:RESULT_CHARS_FOR_LLM].rstrip() + TRIMMED


def notice_message(delegation: Delegation) -> dict:
    """The message asking the LLM to announce a Delegation's Result.

    The LLM writes the spoken summary from the full Result.
    """
    result = delegation.result
    assert result is not None
    text = _for_the_llm_to_read(result.text)
    if result.ok:
        outcome = f"Ha terminado. Resultado:\n{text}"
    else:
        outcome = f"Ha fallado. Motivo: {text}"
    return {
        "role": "developer",
        "content": (
            "Aviso de una Delegación: anúnciaselo ahora al usuario en una o dos frases y dile"
            f" que el detalle está en la app. Encargo: «{delegation.description}». {outcome}"
        ),
    }


class Announcer(FrameProcessor):
    """Says the inbox's notices, one per Idle, as assistant Turns.

    It takes the Idle from the assistant's state passing towards the client
    (`protocol.state_message`): the same one the app sees, the Voice loop's and
    also the supervisor's, which doesn't go through `AssistantState` and which
    restarts the Idle when it is awake again. In Idle the user is neither
    speaking nor holding the control, and the assistant is neither thinking nor
    speaking. It has to last `IDLE_BEFORE_NOTICE_S`, so as not to step on a
    response about to start (the acknowledgement comes right after the tool) or
    on the user who is about to answer. After a notice another Idle is needed
    for the next one.

    It only exists while there is a connection: without an Active device, the notices wait.
    """

    def __init__(self, manager: DelegationManager, accepts_voice: Callable[[], bool]):
        super().__init__()
        self._manager = manager
        self._accepts_voice = accepts_voice
        self._state: str = Activity.IDLE
        self._idle_since: float | None = None
        self._watcher: asyncio.Task | None = None
        self._events: asyncio.Queue[dict] = asyncio.Queue()
        self._forwarder: asyncio.Task | None = None
        self._unsubscribe: Callable[[], None] | None = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)
        match frame:
            case StartFrame():
                self._idle_since = self._now()
                self._watcher = self.create_task(self._watch())
                self._forwarder = self.create_task(self._forward_events())
                self._unsubscribe = self._manager.subscribe(self._events.put_nowait)
            case EndFrame() | CancelFrame():
                if self._unsubscribe:
                    self._unsubscribe()
                for task in (self._watcher, self._forwarder):
                    if task:
                        await self.cancel_task(task)
            case RTVIServerMessageFrame(data=data) if (state := state_of_message(data)):
                self._state = state
                self._idle_since = self._now() if state == Activity.IDLE else None
            case LLMFullResponseEndFrame() | InterruptionFrame() if (
                self._state == Activity.IDLE and self._idle_since is None
            ):
                # A notice that said nothing doesn't change the state: the Idle starts again.
                self._idle_since = self._now()

    def _now(self) -> float:
        return asyncio.get_running_loop().time()

    async def _watch(self):
        while True:
            await asyncio.sleep(IDLE_POLL_S)
            if self._idle() and (notice := self._manager.pop_notice()):
                self._idle_since = None
                await self.push_frame(
                    LLMMessagesAppendFrame(messages=[notice_message(notice)], run_llm=True),
                    FrameDirection.UPSTREAM,
                )

    async def _forward_events(self):
        while True:
            message = await self._events.get()
            await self.push_frame(RTVIServerMessageFrame(data=message))

    def _idle(self) -> bool:
        return (
            self._idle_since is not None
            and self._now() - self._idle_since >= IDLE_BEFORE_NOTICE_S
            and self._accepts_voice()
        )
