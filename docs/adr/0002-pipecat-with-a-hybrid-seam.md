# Pipecat is the skeleton of the Voice loop; the only port of our own is the Delegated agent

The Voice loop is built on Pipecat, with the version pinned (`==`). Each upgrade goes in its own commit, after reviewing the changelog. The ports of the model stages and of the transport are Pipecat's: `STTService`, `LLMService`, `TTSService`, `VADAnalyzer`, `BaseTurnAnalyzer` and `SmallWebRTCTransport`. Each model is an adapter on those ports: the Pipecat service as is if the model's server speaks a protocol it already covers (e.g. OpenAI) and, if not, a subclass of our own of the base service. We don't wrap Pipecat in ports of our own.

The only port of our own is the **Delegated agent**: `async run(brief) -> Result`, cancellable with asyncio cancellation and without intermediate progress. On top of it sits a module of ours, the Delegation manager, which keeps the jobs' states, the inbox of Notices and the tools the LLM sees. The Persona isn't a port: it is configuration data for the LLM and the TTS. The history is Pipecat's context.

The domain rules Pipecat doesn't ship with (the cut mark in the history, the False interruption, the Turn merge, the chain-of-thought filter and the Hush control) go in *FrameProcessors* of our own inside the pipeline, never inside the adapters. The events between client and server travel over RTVI, with messages of our own where it falls short. The tests build the whole Voice loop with fake adapters on each port.

## Considered Options

- **An orchestrator of our own with asyncio and aiortc.** Rejected because it forces rewriting exactly the hardest part: the WebRTC signalling, the chained cancellation on interrupting, the cancellable playback queue and keeping the history in sync with what got heard. It is the part where the current `main.py` fails (#6).
- **Ports of our own with Pipecat as one more adapter**, behind a "Voice loop" port. It would isolate the code from the changes in Pipecat's API, which ships a release every ~2 weeks. Rejected because each port of our own would have a single adapter, that is, a hypothetical seam, and it would duplicate Pipecat's contracts (frames and cancellation). That risk is covered by pinning the version.
- **LiveKit Agents, TEN, FastRTC and Vocode**, rejected in the transport research (#6).
