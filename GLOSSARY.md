# Glossary

The code and the docs use the English terms; the product (the Persona, the spoken text and the UI) speaks Spanish, so each term also gives the Spanish word it goes by there.

**Eclipse**
The product's final name: the local voice assistant as a whole. It replaced **Aigis** in the rebranding (#48): it is the `product_name`, the package and the CLI (`eclipse`).
_Avoid_: using it as the name of the assistant's personality.

**Aigis**
The product's provisional working name until the rebranding to **Eclipse** (#48). Only the repo (`davd-snchz/Aigis`), its folder and the historical documents keep it; the **Persona** already introduces itself as Eclipse. It isn't the fictional character of the prototype.

**Persona**
The assistant's personality and voice: system prompt + reference voice the TTS clones. Independent of the product's name. It has no name of its own: it introduces itself with the product's name.
_Spanish_: Persona. _Avoid_: character, avatar.

**Push-to-talk mode**
The default Listening mode: the user holds a control down while speaking; releasing it marks the end of the Turn, without a turn detector.
_Spanish_: Modo push-to-talk.

**Hands-free mode**
The alternative Listening mode (a toggle): the mic is always open and the VAD + turn detector decide when the user speaks and when they have finished.
_Spanish_: Modo manos libres. _Avoid_: open VAD (the VAD is a piece, not the mode).

**Turn**
One complete intervention of a speaker (user or assistant).
_Spanish_: Turno.

**Turn merge**
When the user interrupts while the assistant is thinking, the response is discarded without a trace and two user Turns are left in a row: the new one completes the previous one, so both reach the LLM as a single Turn. The app shows what was merged after a «+».
_Spanish_: unión de Turnos.

**Response latency**
The time from when the user finishes speaking (releases the control or stops talking) until they hear the assistant's first audio. It is measured from the user's ear, not from what the server marks.
_Spanish_: Latencia de respuesta.

**Interruption**
When the user takes the floor while the assistant thinks or speaks; the assistant goes quiet and discards what it did not get to say. In push-to-talk, pressing the control triggers it; in hands-free, detected voice. **Hush** is the same Interruption without a user Turn.
_Spanish_: Interrupción. _Avoid_: barge-in (in Spanish prose).

**False interruption**
In hands-free, a noise, a cough or an echo that looked like an **Interruption** but held no words. While it is being decided, the assistant lowers its voice without going quiet; if it turns out false, it gets its volume back and goes on.
_Spanish_: Interrupción falsa.

**Voice loop**
The cycle that turns what the user says into the assistant's spoken response: listen, transcribe, think and speak, Interruption included. **Delegation** stays outside: the Voice loop launches it, but doesn't contain it.
_Spanish_: Bucle de voz. _Avoid_: pipeline, orchestrator (in prose).

**Delegation**
When the assistant's LLM hands a task to a **Delegated agent**. It is always asynchronous: the assistant acknowledges the brief, the conversation goes on and the result is announced later, when **Idle**.
_Spanish_: Delegación.

**Delegated agent**
An external agent, more capable than the assistant, that receives a brief and returns a result without asking anything halfway. It can be local or in the cloud.
_Spanish_: Agente delegado. _Avoid_: subagent, worker.

**Active device**
The only device the assistant is being spoken with at a given moment. There is a single conversation: when another device connects, it becomes the Active device and the previous one is disconnected. The conversation and the **Delegations** in progress go on in the new one.
_Spanish_: Dispositivo activo. _Avoid_: session, client (in prose).

**Idle**
The moment nobody has the floor: the assistant isn't speaking, the user isn't speaking and no push-to-talk control is held down. Only when Idle does the assistant take the floor on its own initiative, for example to announce the result of a **Delegation**.
_Spanish_: Reposo. _Avoid_: confusing it with **Asleep**.

**Asleep**
The assistant's state without models loaded: it can neither listen nor speak, but it keeps running the **Delegations** in progress. It goes to sleep after a while without an **Active device** or when the user asks.
_Spanish_: Dormido. _Avoid_: confusing it with **Idle**, off.

**Wake**
Going from **Asleep** to being able to converse. While waking, the assistant doesn't accept voice.
_Spanish_: Despertar.
