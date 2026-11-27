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
The LLM emits inline control tags from 5 core emotions (`neutral`, `welcome`, `explain`, `nod`, `happy`) plus the optional `thinking` slot at the start of clauses.
`EmotionTextFilter` strips all control tags and Unicode emojis before text reaches TTS or subtitles.
On the browser side, `EmotionController` automatically rotates multi-variant speaking motions (`demo_explain_base`, `demo_explain_left`, `demo_explain_right`, `demo_explain`, and `nod`) while enforcing hold intervals, per-emotion cooldowns, consecutive heavy-action prevention, tail-time protection, and N-1 frame-anchor transitions so clips seamlessly bridge to frame 0 of the next state.

## How is the optional `thinking` slot triggered?
By default `thinking_trigger_ms` is `0` so automatic timeouts never interrupt normal replies. `thinking` is triggered explicitly via `[emo:thinking]`, keyword fallback, or when `thinking_trigger_ms > 0` is configured for long-running tool calls.

## What happens on user barge-in (interrupt)?
Clicking interrupt sends a cancel signal immediately, closes the active upstream LLM SSE stream (`llm.interrupt(turn_id)`), stops active audio generation/playback, and issues `set_avatar(idle, immediate=true)` so the digital human returns to breathing idle without lag.
