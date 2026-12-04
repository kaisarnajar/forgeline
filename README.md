# Forgeline

Forgeline is an AI coding agent.

![Forgeline writing a function and saving it to a file](docs/screenshots/chat.jpg)

## Status

Early development. Right now Forgeline is a chat app: a Next.js frontend
talks to a FastAPI backend, and the backend talks to the model.

```
frontend (Next.js, :3000)  -->  backend (FastAPI, :8000)  -->  model (Ollama, Groq, OpenRouter, ...)
client.py (terminal)       -->
```

## Features

- **Agent loop with tools.** The model can call tools, see their results and
  keep going until it has an answer (see Nags below for loops that get stuck):

  | Tool | What it does |
  |---|---|
  | `read_file` | Reads a file, with line numbers |
  | `write_file` | Creates a file, or replaces a whole file |
  | `edit_file` | Replaces one exact piece of text in a file |
  | `list_files` | Finds files by glob pattern, like `**/*.py` |
  | `search_files` | Searches file contents with a regular expression |
  | `run_command` | Runs one simple command from an allowed list (`ls`, `grep`, `git status`, ...) |
  | `load_skill` | Loads a skill's full instructions (see Skills below) |
  | `unload_skill` | Drops a loaded skill's instructions from the conversation once it's done with them |
  | `worktree` | Creates or lists git worktrees of a repo in the workspace (see Git worktrees below) |
  | `run_subagents` | Hands 2–4 independent tasks to sub agents that work in parallel; `explore` ones are read-only (see Sub agents below) |
  | `check_background` | Checks whether the background sub agents are still running |
  | `team` | Hires teammates and runs a list of tasks through them (see Autonomous teams below) |

- **Nags.** If the agent loop gets stuck calling tools, Forgeline steps in. After
  8 tool calls it adds a soft reminder for the model ("you've used 8 tool calls;
  answer now if you have enough"). After 16 it adds a hard one ("stop, that's too
  many") and makes one last call without tools, so the model has to sum up what it
  did and why the task can't be finished. Both show in the chat; a plan step or
  sub agent stopped this way is marked ✕.
- **Streamed tool execution.** When the model asks for several tools in one
  reply, each one starts as soon as its call has streamed in, while the model is
  still writing the next. They still run one at a time, in order. (`run_subagents`
  waits for the reply to end, and so does any call after it.)
- **Sandbox.** The tools can only reach the [workspace/](workspace/) folder.
  Paths that try to leave it (`../`, absolute paths, symlinks) are refused,
  so the agent can't change Forgeline itself or anything else on your computer.
- **Safety check.** Before Forgeline acts on a message, one quick model call
  decides whether it asks for something clearly harmful (malware, breaking into
  other people's systems, stealing passwords). If so, Forgeline refuses with a
  short reason and does nothing else. Normal coding work, deleting files included,
  goes through. It shows in Inspect as "Safety check".
- **Context compression (auto-compact).** Before each message goes to the
  model, Forgeline counts the tokens of the request. If it's over 6,000, it
  first asks the model for a short summary of the earlier messages, then sends
  the summary plus your new message. From then on the summary is sent instead
  of the earlier messages, so the chat fits in the model's context. The summary
  call shows in Inspect.
- **Streaming replies.** Answers appear piece by piece as the model writes them.
- **Next-prompt suggestions.** When your latest message is an earlier one with
  one word swapped ("fibonacci in Python" → "fibonacci in C++"), Forgeline
  suggests the same swap on your other messages ("twoSum in C++") as chips
  above the chat box; click one to send it. Worked out from the chat history
  with a simple rule in the browser, with no extra model call.
- **Stop.** While a reply runs, the send button turns into Stop. It ends the
  reply right away: the model stops writing (its connection is closed), tools
  still waiting don't start, and no further plan steps, sub agents or teammate
  tasks run. A tool already running finishes first.
- **Works with any OpenAI-compatible model.** Local Ollama by default; Groq,
  OpenRouter and others through environment variables.
- **System prompt.** Every request starts with the prompt in
  [backend/system_prompt.md](backend/system_prompt.md), followed by the
  operating system Forgeline runs on (so the model suggests `brew`, not
  `apt-get`, on a Mac). Edits apply to the next message, no restart needed.
- **Project instructions (`agent.md`).** Like `CLAUDE.md` for Claude Code: every
  `agent.md` is added to the system prompt on every request, most specific
  first: one in a project folder (like `calculator/agent.md`, for work in that
  folder), the workspace's own, then your user-wide `~/.forgeline/agent.md` (for
  every workspace). Where they disagree, the more specific one wins. Use them for
  conventions, commands and rules. Edits apply to the next message.
- **Plan and execute.** Every message first goes to a planning call that decides:
  small requests (a question, a quick change) get "NO PLAN" and a normal answer,
  big tasks get a plan. `/plan <task>` always plans. The model splits
  the task into 2–6 steps, shown as a checklist in the chat. Each step then runs
  through the agent loop in turn, with a spinner on the step in progress and a ✓
  when it's done. When all steps are finished, the model sums up what was done.
  Each step sees the earlier steps' results but not their tool output, to keep
  the context small. The planning call shows in Inspect.
- **Sub agents.** The main agent can hand independent tasks (like creating
  separate files) to up to 4 sub agents with `run_subagents`. They run in
  parallel, each with its own fresh context (just the system prompt and its
  task) and the normal tools; sub agents can't start more sub agents. Only each
  sub agent's final answer goes back to the main agent, which then carries on.
  The chat shows a "Sub agents" card with a spinner per sub agent, and Inspect
  shows each sub agent's model calls. With Ollama, the model calls run truly in
  parallel only if `OLLAMA_NUM_PARALLEL` is above 1; otherwise they take turns.
- **Background sub agents.** Sub agents run in the background, so the main agent
  doesn't wait: it says they're on it, and you can keep chatting while their card
  updates. When they finish, their results go back to the main agent as a "Sub
  agents finished" note, and it gets a turn to act on them. If it's busy answering
  you at that moment, the note waits until that reply ends; it never interrupts a
  reply. Inside a plan, sub agents still finish before the next step starts, since
  the next step needs their results.
- **Autonomous teams.** The main agent (the lead) has one `team` tool. With
  `action=hire` it adds up to 4 named teammates, each with a role. With
  `action=run` it hands the team a list of tasks: they go into a shared queue,
  and each teammate pulls the next one itself (under a lock), does it, reports,
  and repeats. A free teammate never sits idle waiting to be assigned something,
  and when the queue is empty everyone stops. The lead waits until every task is
  reported, and the chat shows each report as `[sam] ✓ ...`. `action=status`
  lists who's working and how many tasks are left. Unlike a one-shot sub agent, a
  teammate keeps its message history across tasks, so later work can build on
  earlier work. It's hub and spoke: teammates never talk to each other, and report
  only to the lead. Each runs its own quiet agent loop on a background thread.
  Each chat has its own team, kept in memory; Inspect labels a teammate's calls
  with its name.
- **Git worktrees.** A worktree is a second working folder backed by the same
  repo, checked out to its own branch: a file written in one can't touch the
  other. The `worktree` tool's `create` action runs `git worktree add
  worktrees/<branch> -b <branch>` inside a repo in the workspace, so the agent (or
  each sub agent or teammate) can try an approach in its own folder while the
  main folder stays untouched; `list` shows them. The repo must already be a git
  repository (Forgeline doesn't run `git init`), and `worktrees/` is added to the
  repo's `.git/info/exclude` so it doesn't show up in the main folder's `git
  status`. Comparing, merging the winner (`git merge exp-a`) and removing the rest
  (`git worktree remove worktrees/exp-b`) is plain git, done by you. `/worktrees`
  lists every repo in the workspace with its worktrees.
- **Saved chats.** The sidebar on the left lists your chats, newest first. Click
  one to go back to it (its Inspect history comes back too), start a new one with
  "+ New chat", pin one to the Pinned section at the top with the pin icon, or
  delete one with the bin icon (it asks first). Each chat is saved after every
  reply. For now they're kept in the backend's memory, so they're gone when the
  backend restarts; a database comes later. Chats don't share anything: each one
  starts with no memory of the others.
- **Skills.** Instructions for specific tasks that would be too long to send
  every time. Each is a `skills/<name>/SKILL.md` file: front-matter
  (`name` and `description` between `---` lines), then the full instructions.
  They come from two places: Forgeline's own `skills/` (like
  [code-review](skills/code-review/SKILL.md)) and the workspace's `skills/` (like
  [python-tests](workspace/skills/python-tests/SKILL.md)); a workspace skill with
  the same name replaces Forgeline's. Only the names and descriptions go into the
  system prompt; the model calls `load_skill` to read the full instructions when
  a task matches.
- **Thinking models.** For models that reason before answering (like
  `qwen3.5`), the reasoning streams live and folds up once the answer starts.
- **Inspect.** A DevTools-style window for every message in the current chat:
  all model calls listed on the left (planning, main agent, sub agents, with
  token counts and what each returned), and the chosen call on the right, with
  its tool calls and results, and the exact request and response as a foldable
  JSON tree.
- **Slash commands** typed in the chat box, with suggestions as you type:

  | Command | What it does |
  |---|---|
  | `/inspect` | Opens the Inspect panel |
  | `/clear` | Clears the chat and starts fresh |
  | `/model` | Lists the models Ollama has downloaded and switches between them |
  | `/compact` | Summarizes the whole chat now, whatever its size; the summary is sent instead of the earlier messages from then on |
  | `/plan <task>` | Always plans the task first, then does it step by step (see Plan and execute above) |
  | `/worktrees` | Lists every git repo in the workspace with its worktrees: folder, commit and branch |
  | `/tokens` | Shows where the chat's tokens go: system prompt, tool definitions, messages, tool calls, tool results and the reply (also opens by clicking the token count above the chat box) |

## Screenshots

**Thinking models:** the reasoning streams in live, above the answer.

![A thinking model's reasoning streaming in](docs/screenshots/thinking.jpg)

**Inspect:** every model call in the chat on the left; the chosen call's tool call,
result and exact request/response on the right.

![The Inspect window showing a write_file call](docs/screenshots/inspect.jpg)

**Slash commands:** type `/` to see what's available.

![Slash command suggestions](docs/screenshots/commands.jpg)

**`/model`:** pick one of Ollama's downloaded models. Forgeline unloads the
current one and loads the new one.

![The model picker](docs/screenshots/model-picker.jpg)

## How it works

What happens when you send a message:

```
browser ──POST /chat──> main.py        builds the request: system prompt + the chat so far
                          │
                          ├─ compaction.py   too many tokens? summarize the earlier messages first
                          │
                          ├─ safety.py       harmful request? refuse it, and stop here
                          │
                          └─ plan.py         planner: does this need a plan?
                               │
                               ├─ no:  agent.py   agent loop: model → tools → model → ... → answer
                               └─ yes: agent.py   one agent loop per step, then a short report
                                         │
                                         └─ tools.py   read/write/edit files, run commands,
                                                       load skills, run sub agents
browser <──events (SSE)── text, tool lines, plan steps, ... as they happen
```

Every model call goes through `model.py`, which also records it for Inspect.

## Project structure

```
backend/
  main.py             The HTTP endpoints: /chat, /compact, /inspect, /tokens, /models, /model, /jobs, /chats
  chats.py            Saved chats for the sidebar (in memory for now)
  agent.py            The agent loop, the nags, sub agents and the team tools
  team.py             Autonomous teams: the roster, the shared task queue, the work loops
  jobs.py             Background sub agent jobs, followed by the browser at /jobs
  safety.py           The safety check on each new message
  stop.py             The Stop button: each reply's stop flag
  plan.py             Plan and execute
  compaction.py       Context compression (auto-compact and /compact)
  token_count.py      The /tokens breakdown
  prompts.py          The system prompt and the other prompts (summary, planner, nags, ...)
  tools.py            The agent's tools, the sandbox check, worktrees and skills
  model.py            Talks to the model (and to Ollama for /model)
  system_prompt.md    The base system prompt sent with every request
frontend/             Next.js (React + TypeScript) app
  app/layout.tsx      Page shell
  app/page.tsx        The chat page: its state, sending messages, slash commands, keys
  app/api.ts          Talking to the backend: requests, the /chat event stream, the history sent
  app/types.ts        Shared types (messages, tasks, token counts)
  app/hooks.ts        Close-on-Escape/outside-click, and auto-scroll
  app/Header.tsx      Top bar: logo, model badge, New chat, Inspect
  app/Sidebar.tsx     Saved chats on the left: open, New chat, pin, delete
  app/ConfirmDialog.tsx  Our own confirm dialog (instead of the browser's)
  app/MessageList.tsx The chat messages and the welcome screen
  app/PlanCard.tsx    The plan and sub agents checklists
  app/StatusLine.tsx  The token count above the chat box and its breakdown panel
  app/PickList.tsx    The pop-up list for slash commands and the model picker
  app/Markdown.tsx    Renders replies as Markdown
  app/InspectPanel.tsx The Inspect panel
  app/Inspector.tsx   Inspect: the list of model calls and the chosen call's details
  app/JsonTree.tsx    A foldable JSON tree, used in Inspect
  app/suggest.ts      Next-prompt suggestions from the chat history
  app/globals.css     Styles
  next.config.ts      Forwards API calls to the backend
workspace/            The agent's sandbox (files the agent creates are ignored by git)
  agent.md            Project instructions, sent with every message
  skills/             Skills: front-matter sent every time, instructions on demand
skills/               Skills that ship with Forgeline (the workspace's replace them by name)
client.py             Terminal client for quick tests
docs/screenshots/     Screenshots used in this README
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

5. Open http://localhost:3000 in your browser and start chatting.
   Or, from a terminal:

   ```bash
   python client.py "Hello!"
   ```

## Choosing a model

The backend talks to any OpenAI-compatible API. Set these environment
variables before starting it:

| Variable | Default |
|---|---|
| `FORGELINE_BASE_URL` | `http://localhost:11434/v1` (local Ollama) |
| `FORGELINE_API_KEY` | `ollama` (not needed for Ollama) |
| `FORGELINE_MODEL` | `devstral-small-2:24b` (the starting model; `/model` can switch it) |
| `FORGELINE_WORKSPACE` | `workspace/` in this project (the only folder the tools can reach) |
| `FORGELINE_COMPRESS_AT` | `6000` (tokens; above this the chat is summarized) |

For example, to use Groq:

```bash
FORGELINE_BASE_URL=https://api.groq.com/openai/v1 \
FORGELINE_API_KEY=your-key \
FORGELINE_MODEL=some-groq-model \
uvicorn backend.main:app
```

`/model` works with Ollama only, since it loads and unloads models there.

## Repository

https://github.com/kaisarnajar/forgeline
