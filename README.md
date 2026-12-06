# Forgeline

Forgeline is an AI coding agent: a chat app where the model reads, writes and
edits code in a sandboxed workspace.

![Forgeline writing a function and saving it to a file](docs/screenshots/chat.png)

```
frontend (Next.js, :3000)  -->  backend (FastAPI, :8000)  -->  model (Ollama, Groq, OpenRouter, ...)
client.py (terminal)       -->
```

## Features

### The agent

- **Agent loop.** The model calls tools, sees the results and keeps going until
  it has an answer. Tools start as soon as their call streams in.
- **Nags.** After 8 tool calls the model gets a soft reminder to wrap up; after
  16 it must stop and sum up.
- **Plan and execute.** A planner decides whether a message needs a plan. Big
  tasks are split into 2–6 steps, shown as a checklist and run one by one.
  `/plan <task>` always plans.
- **Sub agents.** Up to 4 sub agents work on independent tasks in parallel, in
  the background, each with a fresh context. `explore` ones are read-only.
- **Teams.** The agent can hire up to 4 teammates who pull tasks from a shared
  queue and keep their history between tasks.
- **Stop.** While a reply runs, the send button becomes Stop: the model stops
  writing and nothing new starts. A tool already running finishes first.

### Tools

| Tool | What it does |
|---|---|
| `read_file` | Reads a file, with line numbers |
| `write_file` | Creates or replaces a file |
| `edit_file` | Replaces one exact piece of text in a file |
| `list_files` | Finds files by glob pattern, like `**/*.py` |
| `search_files` | Searches file contents with a regular expression |
| `run_command` | Runs one command from an allowed list (`ls`, `grep`, `git status`, ...) |
| `load_skill` / `unload_skill` | Loads a skill's instructions, or drops them when done |
| `worktree` | Creates or lists git worktrees of a repo in the workspace |
| `run_subagents` | Hands 2–4 independent tasks to sub agents |
| `check_background` | Checks whether background sub agents are still running |
| `team` | Hires teammates and runs a list of tasks through them |

### Context and safety

- **Sandbox.** Tools can only reach the [workspace/](workspace/) folder.
- **Safety check.** One quick model call refuses clearly harmful requests
  (malware, break-ins, stealing passwords) before anything else runs.
- **System prompt.** [backend/system_prompt.md](backend/system_prompt.md), plus
  the operating system Forgeline runs on.
- **`agent.md`.** Project instructions, like `CLAUDE.md`. Read from project
  folders, the workspace and `~/.forgeline/agent.md`; the most specific wins.
- **Skills.** `skills/<name>/SKILL.md` files from Forgeline's own `skills/` and
  the workspace's (which win by name). Only names and descriptions are sent;
  the model loads the full text when needed.
- **Auto-compact.** Over 6,000 tokens, earlier messages are replaced by a summary.

### The app

- **Streaming replies**, with a thinking model's reasoning shown live.
- **Saved chats** in the sidebar: open, pin, delete. Kept in memory for now.
- **Next-prompt suggestions.** Swap one word in an earlier message ("fibonacci
  in Python" → "fibonacci in C++") and Forgeline suggests the same swap for
  your other messages.
- **Inspect.** Every model call of the chat, with the exact request and response.
- **Slash commands:**

  | Command | What it does |
  |---|---|
  | `/inspect` | Opens the Inspect panel |
  | `/clear` | Starts a fresh chat |
  | `/model` | Switches between Ollama's downloaded models, or the hosted API's models |
  | `/compact` | Summarizes the chat now |
  | `/plan <task>` | Plans the task first, then does it step by step |
  | `/worktrees` | Lists every repo in the workspace with its worktrees |
  | `/tokens` | Shows where the chat's tokens go |

![Slash command suggestions above the chat box](docs/screenshots/commands.png)

![The Inspect window showing a write_file call](docs/screenshots/inspect.png)

## How it works

```
browser ──POST /chat──> main.py
                          ├─ compaction.py   too many tokens? summarize first
                          ├─ safety.py       harmful? refuse and stop
                          └─ plan.py         needs a plan?
                               ├─ no:  agent.py   model → tools → model → ... → answer
                               └─ yes: agent.py   one agent loop per step, then a report
browser <──events (SSE)── text, tool lines, plan steps, ...
```

## Project structure

```
backend/            FastAPI app: agent loop, tools, planner, sub agents, teams
frontend/           Next.js chat app
workspace/          The agent's sandbox, with its agent.md and skills
skills/             Skills that ship with Forgeline
client.py           Terminal client for quick tests
docs/screenshots/   Screenshots for this README
```

## Run it

1. Install dependencies (Python 3.12+ and Node.js 20.9+):

   ```bash
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   cd frontend && npm install && cd ..
   ```

2. Start Ollama with an 8K context and pull the model:

   ```bash
   OLLAMA_CONTEXT_LENGTH=8192 ollama serve
   ollama pull devstral-small-2:24b
   ```

3. Start the backend:

   ```bash
   uvicorn backend.main:app
   ```

4. In a second terminal, start the frontend:

   ```bash
   cd frontend && npm run dev
   ```

5. Open http://localhost:3000, or chat from a terminal:

   ```bash
   python client.py "Hello!"
   ```

## Choosing a model

The backend talks to any OpenAI-compatible API:

| Variable | Default |
|---|---|
| `FORGELINE_BASE_URL` | `http://localhost:11434/v1` (local Ollama) |
| `FORGELINE_API_KEY` | `ollama` |
| `FORGELINE_MODEL` | `devstral-small-2:24b` |
| `FORGELINE_WORKSPACE` | `workspace/` |
| `FORGELINE_COMPRESS_AT` | `6000` tokens |

For example, Groq:

```bash
FORGELINE_BASE_URL=https://api.groq.com/openai/v1 \
FORGELINE_API_KEY=your-key \
FORGELINE_MODEL=some-groq-model \
uvicorn backend.main:app
```

`/model` lists the models the API offers (its `/models` endpoint) and switches between them.
