# Forgeline

An AI coding agent: a chat app where the model reads, writes and edits code in a
sandboxed workspace.

![Forgeline writing a function to a file, with a suggested next prompt](docs/screenshots/chat.png)

```
frontend (Next.js, :3000)  -->  backend (FastAPI, :8000)  -->  model (Ollama, Claude, Groq, OpenRouter, ...)
```

## The agent

- **Agent loop.** The model calls tools, sees the results and keeps going until
  it has an answer.
- **Streamed tool execution.** A tool starts as soon as its call streams in,
  while the model is still writing.
- **Tool-call limits.** After 8 tool calls the model is reminded to wrap up;
  at 16 it gets no more tools and must sum up. The cap holds even when one reply
  asks for many tools at once: the extra calls aren't run.
- **Stop.** While a reply runs, the send button becomes Stop and ends it at once.

### Plan and execute

A planner decides whether a message needs a plan. Big tasks are split into 2–6
steps, shown as a checklist and run one by one; each step gets the earlier
steps' tool results, shortened if they grow too big. `/plan <task>` always plans.

![A plan with five finished steps](docs/screenshots/plan.png)

### Sub agents

Up to 4 sub agents work on independent tasks in parallel, each with a fresh
context. They run in the background and report back when done; the agent can
check on them with `check_background`. `explore` sub agents are read-only.
Inside a plan, the step waits for them.

![Two sub agents summarizing files in parallel](docs/screenshots/subagents.png)

### Teams

The agent hires up to 4 teammates, each with a name and role. They take tasks
from a shared queue in parallel and keep their history between tasks, so later
tasks can build on earlier ones.

![Two teammates each creating a file](docs/screenshots/team.png)

### Tools

| Tool | What it does |
|---|---|
| `read_file` | Reads a file, with line numbers |
| `write_file` | Creates or replaces a file |
| `edit_file` | Replaces one exact piece of text in a file |
| `delete_file` | Deletes a file or an empty folder |
| `move_file` | Moves or renames a file or folder, never replacing one |
| `list_files` | Finds files by glob pattern, like `**/*.py` |
| `search_files` | Searches file contents with a regular expression |
| `run_command` | Runs one command from an allowed list (`ls`, `grep`, `git status`, ...) |
| `run_python` | Runs a Python script or a folder's unit tests, in a sandbox |
| `fetch_url` | Reads a web page as plain text; local and private addresses are blocked |
| `web_search` | Searches the web with DuckDuckGo and returns the top results |
| `load_skill` / `unload_skill` | Loads a skill's instructions, or drops them when done |
| `worktree` | Creates or lists git worktrees of a repo in the workspace |
| `run_subagents` | Hands 2–4 independent tasks to sub agents |
| `check_background` | Checks whether background sub agents are still running |
| `tool_search` | Finds and loads deferred tools (MCP tools) by what they do or by name |
| `team` | Hires teammates, runs tasks through them, or shows their status |

### MCP servers

Forgeline connects to [MCP](https://modelcontextprotocol.io) servers and gives
their tools to the agent, sub agents and teammates. List them in `mcp.json` at
the project root, in the same format as Claude Desktop (see
[mcp.example.json](mcp.example.json)); it's ignored by git, since it can hold
tokens:

```json
{
  "mcpServers": {
    "github": { "command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"],
                "env": { "GITHUB_PERSONAL_ACCESS_TOKEN": "your-token" } },
    "docs":   { "url": "https://example.com/mcp", "headers": { "Authorization": "Bearer your-token" } }
  }
}
```

- `command` + `args` (+ `env`, `cwd`) starts a local server; `url` (+ `headers`)
  connects to one over HTTP.
- Tools are named `mcp__<server>__<tool>`. `tools: [...]` keeps only those tools.
- **Tool search.** MCP tools aren't sent with every request: the system prompt
  lists only their names, and the agent calls `tool_search` ("directory tree",
  or `select:<name>`) to load the ones it needs for the rest of the reply. With
  the filesystem server connected, that cut each request from about 6,200
  tokens to 3,300. `"defer": false` keeps a server's tools always loaded.
- MCP servers run with your permissions, outside the sandbox, so every MCP tool
  asks first in approval mode, unless its server has `"trust": true`.
- Tools a server marks read-only also go to `explore` sub agents.
- `"disabled": true` skips a server. Servers connect when the backend starts;
  restart it after changing `mcp.json`. `/mcp` shows each server and its tools.

### Hooks

Hooks are your own shell commands, run at four moments of the agent's work. List
them in `hooks.json` at the project root (see
[hooks.example.json](hooks.example.json) and [examples/hooks/](examples/hooks/));
it's read on every event, so edits apply at once:

```json
{
  "hooks": {
    "UserPromptSubmit": [{ "command": "python3 ../examples/hooks/no_secrets.py" }],
    "PreToolUse":  [{ "matcher": "write_file|edit_file", "command": "python3 ../examples/hooks/protect.py" }],
    "PostToolUse": [{ "matcher": "write_file|edit_file", "command": "python3 ../examples/hooks/check_syntax.py" }],
    "Stop":        [{ "command": "python3 -m unittest discover -q 2>&1 | tail -1" }]
  }
}
```

| Event | When | What the hook can do |
|---|---|---|
| `UserPromptSubmit` | Before your message goes to the model | Block it, or add context (its output) |
| `PreToolUse` | Before a tool runs, and before its approval card | Block it; the model gets the reason |
| `PostToolUse` | After a tool ran | Add its output to the tool's result |
| `Stop` | When the reply is finished | Report something in the chat |

- A hook gets the event as JSON on stdin (the prompt, or the tool, its arguments
  and result) and runs in the workspace folder, with `FORGELINE_TOOL` and
  `FORGELINE_FILE` set.
- Exit 0 is OK; exit 2 blocks (stderr is the reason); anything else is a failed
  hook, shown in the chat while the work carries on. Hooks stop after 60 seconds.
- `matcher` is a regular expression on the tool name, so `mcp__.*` matches every
  MCP tool. Tool hooks run for sub agents and teammates too.
- Hooks aren't sandboxed: they're your commands, with your permissions.
  `/hooks` lists them.

## Context and safety

- **Sandbox.** File tools only reach [workspace/](workspace/). Commands come
  from an allowed list, one at a time, with no chaining or redirects.
  `run_python` runs in a macOS sandbox: no network, writes only in the
  workspace, no reading the home folder, a clean environment and a 30-second
  limit.
- **Approval mode.** Before a tool that changes something runs (write, edit,
  delete, move, `run_python`, `worktree`), a card asks you to
  Allow or Deny it. Sub agents and teammates ask too, named on the card. A
  denied call tells the model not to try another way. `/approval` turns it off
  or on; it starts on.
- **Safety check.** One quick model call refuses clearly harmful requests
  before anything else runs. A request a provider's own filter blocks is
  refused too.
- **System prompt.** [backend/system_prompt.md](backend/system_prompt.md), plus
  the operating system Forgeline runs on.
- **`agent.md`.** Project instructions, like `CLAUDE.md`. Read from project
  folders, the workspace and `~/.forgeline/agent.md`; the most specific wins.
- **Skills.** `skills/<name>/SKILL.md` from Forgeline's own `skills/` and the
  workspace's (which win by name). Only names and descriptions are sent; the
  model loads the full text when needed.
- **Auto-compact.** Over 6,000 tokens, earlier messages are replaced by a
  summary. `/compact` does it now.

![A harmful request refused by the safety check, shown in Inspect](docs/screenshots/safety.png)

## The app

- **Streaming replies**, with a thinking model's reasoning shown live.
- **Inspect.** Every model call of the chat, with the exact request and
  response: safety check, planning, each agent, sub agent and teammate call.
- **Token count** under the input, and `/tokens` for where the chat's tokens go.
- **Next-prompt suggestions.** After each reply the model guesses your next
  message; Tab uses it.
- **Saved chats** in the sidebar: open, pin, delete. Kept in memory for now.
- **Any model.** Ollama locally, or any OpenAI-compatible API. `/model`
  switches between the models it offers.
- **Terminal client.** `python client.py "Hello!"` for quick tests.

![Inspect showing a teammate's write_file call](docs/screenshots/inspect.png)

### Slash commands

| Command | What it does |
|---|---|
| `/inspect` | Opens the Inspect panel |
| `/clear` | Starts a fresh chat |
| `/model` | Switches the model |
| `/tokens` | Shows where the chat's tokens go |
| `/compact` | Summarizes the chat now |
| `/plan <task>` | Plans the task first, then does it step by step |
| `/worktrees` | Lists every repo in the workspace with its worktrees |
| `/approval` | Turns asking before changes on or off |
| `/mcp` | Lists the MCP servers, whether they connected, and their tools |
| `/hooks` | Lists the hooks that run at each event |
| `/settings` | Opens the settings page |

![The slash command list](docs/screenshots/commands.png)

![The model picker](docs/screenshots/model.png)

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

Then open http://localhost:3000.

## Settings

Click **Settings** in the header (or type `/settings`) to change the model, API
URL and key, limits, approval mode and workspace, and to edit `mcp.json` and
`hooks.json`. Most changes apply at once; MCP servers apply on **Reconnect**,
and the workspace after a restart. The page saves to `settings.json` (ignored
by git, readable only by you, since it can hold an API key);
[settings.example.json](settings.example.json) shows every setting.

Each setting comes from `settings.json`, else its environment variable, else its
default. So these still work, set before starting the backend:

| Variable | Default |
|---|---|
| `FORGELINE_BASE_URL` | `http://localhost:11434/v1` (Ollama) |
| `FORGELINE_API_KEY` | `ollama` |
| `FORGELINE_MODEL` | `devstral-small-2:24b` |
| `FORGELINE_WORKSPACE` | `workspace/` |
| `FORGELINE_COMPRESS_AT` | `6000` tokens |
| `FORGELINE_SOFT_NAG` | `8` tool calls: remind the model to wrap up |
| `FORGELINE_HARD_NAG` | `16` tool calls: no more tools, sum up |
| `FORGELINE_APPROVAL` | `true`: new chats ask before changes |
| `FORGELINE_MCP_CONFIG` | `mcp.json` in the project root |
| `FORGELINE_HOOKS_CONFIG` | `hooks.json` in the project root |

For example, Claude:

```bash
FORGELINE_BASE_URL=https://api.anthropic.com/v1 \
FORGELINE_API_KEY=your-key \
FORGELINE_MODEL=claude-sonnet-5-5 \
FORGELINE_COMPRESS_AT=100000 \
FORGELINE_SOFT_NAG=25 \
FORGELINE_HARD_NAG=50 \
uvicorn backend.main:app
```
