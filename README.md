# Forgeline

An AI coding agent: a chat app where the model reads, writes and edits code in a
sandboxed workspace.

![Forgeline writing a function to a file, with a suggested next prompt](docs/screenshots/chat.png)

## Features

**Plan and execute.** Big tasks are split into 2–6 steps and run one by one.
`/plan <task>` always plans.

![A plan with five finished steps](docs/screenshots/plan.png)

**Sub agents.** Up to 4 run in parallel in the background, each with a fresh
context, and report back when done. `explore` ones are read-only.

![Two sub agents summarizing files in parallel](docs/screenshots/subagents.png)

**Teams.** The agent hires teammates who take tasks from a shared queue and keep
their history between tasks.

![Two teammates each creating a file](docs/screenshots/team.png)

**Inspect.** Every model call of the chat, with the exact request and response.

![Inspect showing a teammate's write_file call](docs/screenshots/inspect.png)

**Slash commands:** `/inspect`, `/clear`, `/model`, `/tokens`, `/compact`,
`/plan`, `/worktrees`.

![The slash command list](docs/screenshots/commands.png)

**Any model.** Ollama locally, or any OpenAI-compatible API (Claude, Groq,
OpenRouter, ...). `/model` switches between the models it offers.

![The model picker](docs/screenshots/model.png)

**Also:**

- **Tools:** `read_file`, `write_file`, `edit_file`, `list_files`,
  `search_files`, `run_command` (an allowed list), `worktree`, skills.
- **Streamed tool execution:** tools start while the model is still writing.
- **Next-prompt suggestions:** after each reply the model guesses your next
  message; Tab uses it.
- **Sandbox and safety:** tools only reach [workspace/](workspace/), and a quick
  check refuses clearly harmful requests.
- **`agent.md` and skills:** project instructions and loadable skills, like
  `CLAUDE.md` and Claude's skills.
- **Auto-compact:** long chats are summarized to save space.
- **Stop:** ends the reply at once.

## Run it

Needs Python 3.12+, Node.js 20.9+ and [Ollama](https://ollama.com).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd frontend && npm install && cd ..
```

```bash
OLLAMA_CONTEXT_LENGTH=8192 ollama serve
ollama pull devstral-small-2:24b
```

```bash
uvicorn backend.main:app
```

```bash
cd frontend && npm run dev
```

Then open http://localhost:3000, or chat from a terminal with
`python client.py "Hello!"`.

## Another model

Set these before starting the backend:

| Variable | Default |
|---|---|
| `FORGELINE_BASE_URL` | `http://localhost:11434/v1` (Ollama) |
| `FORGELINE_API_KEY` | `ollama` |
| `FORGELINE_MODEL` | `devstral-small-2:24b` |
| `FORGELINE_WORKSPACE` | `workspace/` |
| `FORGELINE_COMPRESS_AT` | `6000` tokens |
| `FORGELINE_SOFT_NAG` | `8` tool calls: remind the model to wrap up |
| `FORGELINE_HARD_NAG` | `16` tool calls: no more tools, sum up |

For example, Claude:

```bash
FORGELINE_BASE_URL=https://api.anthropic.com/v1 \
FORGELINE_API_KEY=your-key \
FORGELINE_MODEL=claude-sonnet-5-5 \
FORGELINE_COMPRESS_AT=100000 \
uvicorn backend.main:app
```
