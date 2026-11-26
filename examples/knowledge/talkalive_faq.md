# TalkAlive Open-Source FAQ

## What is TalkAlive?
TalkAlive ("Talk with Real Motion") is an Apache-2.0 open-source modular real-time digital human runtime.
It combines low-latency lip-sync streaming, LLM streaming `[emo:*]` emotion choreography, and a 9-state seamless motion loop workflow.

## How does the 60-second GPU-free quickstart work?
TalkAlive ships with a built-in `mock` LipSync backend, optional `edge_tts` (zero API key), and a zero-build native ES Module web interface.
Run `./scripts/quickstart.sh` on macOS or Linux and open `http://localhost:8000` to experience 9-state emotion switching, tool-call `thinking` cues, and instant barge-in interruption without an NVIDIA GPU.

## What are the 6 pluggable module slots?
1. **ASR** (`openai_whisper`, `sensevoice_local`, or `off` for text-only chat)
2. **LLM** (`openai_compat` covering OpenAI, DeepSeek, Qwen, Ollama, and vLLM)
3. **TTS** (`edge_tts`, `openai_tts`, or `off` for silent subtitles; `f5_tts` and `qwen3_tts` reserved)
4. **LipSync** (`mock` for CPU demo, plus GPU backends `musetalk-1.5`, `quicktalk`, `wav2lip-256`, `wav2lip-384`)
5. **Knowledge** (`local_docs` lightweight Markdown/JSON retriever, or `off`)
6. **Tools** (`get_current_time`, `http_webhook`, or `off`)

## How does `[emo:*]` emotion choreography avoid jump cuts?
The LLM emits inline control tags such as `[emo:welcome]`, `[emo:explain_left]`, or `[emo:happy]` at the start of clauses.
`EmotionTextFilter` strips all control tags and Unicode emojis before text reaches TTS or subtitles.
On the browser side, `EmotionController` enforces hold intervals, per-emotion cooldowns, consecutive heavy-action prevention, tail-time protection, and N-1 frame-anchor transitions so clips seamlessly bridge to frame 0 of the next state.

## What happens when a tool call takes longer than 450ms?
When the pipeline executes any tool call whose latency exceeds `thinking_trigger_ms` (default 450ms), TalkAlive automatically emits `avatar.emotion(emo="thinking", source="tool")` so the digital human smoothly transitions into a natural thinking pose while waiting.

## What happens on user barge-in (interrupt)?
Clicking interrupt sends a cancel signal immediately, stops active audio generation/playback, and issues `set_avatar(idle, immediate=true)` so the digital human returns to breathing idle without lag.
