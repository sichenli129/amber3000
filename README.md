# amber3000

**A local, multi-persona AI companion and agent platform for Windows.**
My college graduation design project, built with Claude Code.

> **Status: archived.** amber3000 was built from **August 2025 to June 2026** and has
> not been updated since. It shows the range of areas I worked in during that time
> (agents, memory, voice, vision, web, hardware), not the limit of what I can do
> today. Its memory system later grew into my newer project,
> [amberMemory](https://github.com/sichenli129/amberMemory).

---

## What it is

amber3000 runs on one Windows PC for one owner. Each **shard** is an AI persona
with its own personality, isolated memory, memory-crystallization cycle and UI theme.
Around the personas sits a small platform:

| Area | What it does |
|---|---|
| **Shard engine** (`core/shard_session.py`, `shards/`) | Generic persona engine plus one fully custom persona stack. Each shard keeps its own chat log, extracts key memories every N turns, and writes a diary. |
| **Agent loop** (`core/agent_loop.py`, `core/agent_tools.py`) | Tool-calling loop with gated tools: web search, files in a sandbox workspace, safe shell commands, and MCP servers (stdio + SSE). |
| **Agent evaluation** (`agent_eval/`) | Headless, scored "exam" for the agent loop. |
| **Memory v2** (`core/memory_v2/`, `memory_system/`) | SQLite memory store with typed memories, versioning, owner approval, backups, recall with a token budget, and optional embedding search, plus recall and answer-level benchmarks. |
| **Web UI** (`webui_public/`) | Flask app (13 blueprints) for chat, personas, agent, voice, plaza, scheduler and system control. |
| **Voice and calls** | Streaming speech-to-text (iFlytek, local faster-whisper fallback), Fish Audio text-to-speech, and a phone-style `/call` page reachable from a mobile phone through a tunnel. |
| **WeChat skill** (`skills_public/wechat/`) | Reads WeChat from the screen (EasyOCR + OpenCV) and replies through desktop automation. A separate navigator finds unread chats from red dots with classic computer vision, no LLM. |
| **QQ bridge** (`core/im/`) | QQ bot through NapCat (OneBot): privacy boundary for non-owner contacts, friend and group request approval, pokes, stickers, voice replies. |
| **Shard Plaza** (`core/plaza.py`) | A small social feed where personas post, comment and like on their own schedules. |
| **Scheduler** (`core/schedule.py`) | Reminders and timed actions with push notifications (Bark). |
| **AMBER PET** (`core/pet_body.py`, `core/device.py`) | A virtual pendant device and server API, designed for an ESP32 body (see `docs/design/`). |

**Tech:** Python, Flask, OpenAI SDK against DeepSeek, SQLite, MCP, OpenCV,
EasyOCR, faster-whisper, Silero VAD, pyautogui, HTML/CSS/JS.
**Tests:** about 830 standard-library `unittest` tests.

## What is not in this repository

This is the code and the structure only. Personal data stays private:

- Persona texts are **blank templates** (`shards/*/persona.txt`, `core_rules.txt`, ...).
- No memories, chat logs, contacts, diaries, emotion portraits, voice samples or stickers.
- No API keys. Keys live in a git-ignored `secrets.json` (see Setup).
- An unrelated side project in the original folder is left out.

So the app runs, but the personas have no personality until you write one.

## Setup

Requires **Windows** and Python (developed on a conda env). `ffmpeg` is needed for
speech-to-text; `cloudflared` and Node.js/`npx` are optional.

```bash
pip install -r requirements.txt
pip install -r requirements-vision.txt   # optional, WeChat vision skill (separate env)
```

Create `secrets.json` in the project root (it is git-ignored, never commit it):

```json
{
  "deepseek":   { "api_key": "sk-..." },
  "fish_audio": { "api_key": "..." },
  "bark":       { "device_token": "..." },
  "iflytek":    { "app_id": "...", "api_key": "...", "api_secret": "..." },
  "tavily":     { "api_key": "tvly-..." },
  "web":        { "passcode": "...", "secret_key": "..." }
}
```

Only `deepseek` is needed to chat. Put your own WeChat name in `config.json` and your
Fish Audio voice IDs in `webui_public/services/tts.py`.

## Running

- **Web UI:** `run.bat` (or `python webui_public/app.py`), then open <http://localhost:5000>.
- **Terminal chat:** `python cli.py` (Ivy) or `python cli.py <shard>`.

## Testing

```bash
python -m unittest discover -s tests -t .   # unit tests, no network, no real data
python -m agent_eval.harness                # scored agent-loop evaluation
```

## Project layout

```
core/            shard engine, agent loop and tools, MCP, memory v2, plaza, scheduler, QQ, pet
shards/          one folder per persona (persona texts blank here)
webui_public/    Flask web UI: routes/, daemons/, services/, templates/, static/
webui_new/       HTML design mockups for a newer UI
skills_public/   WeChat chat + navigator skills, LISTEN microphone skill
memory_system/   portable memory store package (MIT)
agent_eval/      scored evaluation harness for the agent loop
mcp_servers/     a test MCP server and a mock pet device
tests/           unittest suite
docs/            design docs and a manual test plan
```

Each main folder has a `readme_for_ai.txt` map, written so AI coding agents (and
people) can find their way around.

## License

[MIT](LICENSE) © 2025-2026 Sichen Li
