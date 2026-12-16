# Forgeline

An AI coding agent: a chat app where the model reads, writes and edits code in a
sandboxed workspace.

![Forgeline writing a function to a file, with a suggested next prompt](docs/screenshots/chat.png)

```
frontend (Next.js, :3000)  -->  backend (FastAPI, :8000)  -->  model (Ollama or any OpenAI-compatible API)
                                        |
                                        +-->  PostgreSQL (Docker, :5432)
```

## Run it

Needs Python 3.12+, Node.js 20.9+, [Ollama](https://ollama.com) and
[Docker](https://www.docker.com) (for the database).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd frontend && npm install && cd ..

OLLAMA_CONTEXT_LENGTH=8192 ollama serve
ollama pull devstral-small-2:24b
ollama pull nomic-embed-text      # turns text into vectors, for memory search

docker compose up -d              # the database (PostgreSQL), kept in a Docker volume
uvicorn backend.main:app          # backend
cd frontend && npm run dev        # frontend, in another terminal
```

Then open http://localhost:3000.

The database image is `pgvector/pgvector:pg17` (PostgreSQL 17 with vector search). If you
ran Forgeline before it was added, run `docker compose up -d` once to switch; the data stays.

HTTPS uses your system's certificates ([truststore](https://pypi.org/project/truststore/)),
so web tools and hosted models also work behind a company proxy that re-signs traffic.

## The agent

- **Agent loop.** The model calls tools, sees the results and keeps going until it
  has an answer. A tool starts as soon as its call streams in, while the model is
  still writing.
- **Tool-call limits.** At 8 calls the model is reminded to wrap up; at 16 it gets
  no more tools and must sum up.
- **Plan and execute.** Big tasks are split into 2–6 steps and run one by one; each
  step gets the earlier steps' results. `/plan <task>` always plans.
- **Sub agents.** Up to 4 work in parallel, each with a fresh context. In a normal
  chat they run in the background and report back later; inside a plan, the step
  waits. Each task picks an agent type: `explore` (read-only), `general`, or a
  custom one.
- **Teams.** Up to 4 named teammates take tasks from a shared queue and keep their
  history between tasks, so later tasks build on earlier ones. Each can be hired
  as an agent type too.
- **Custom agent types.** A Markdown file in `agents/` (Forgeline's or the
  workspace's) sets a type's instructions, its tools, its model and an optional
  `budget` (the most calls per tool, enforced in code; a task can lower it). Leave
  out `tools` for every tool, and `model` for the main model. Forgeline ships
  [agents/reviewer.md](agents/reviewer.md) and a web
  [agents/researcher.md](agents/researcher.md) with
  `budget: web_search=5, fetch_url=7`:

  ```markdown
  ---
  name: reviewer
  description: Reviews code for bugs and unclear parts; read-only
  tools: read_file, list_files, search_files
  model: qwen3:8b
  ---
  You are a careful code reviewer...
  ```

![A plan with five finished steps](docs/screenshots/plan.png)

**Tools:** read, write, edit, delete, move, list and search files; `run_command` (an
allowed list like `ls`, `grep`, `git status`); `run_python`; `fetch_url` (pages are
cached for a day) and `web_search`; `load_skill` / `unload_skill`; `worktree`; plus
`run_subagents`, `check_background`, `team` and `tool_search`.

## Deep research

`/research <question>` researches a question on the web and writes a report in which
every fact is cited.

1. **Clarify** (side model): a vague question gets up to 3 questions back first.
2. **Brief and plan** (main model): the question becomes a brief, then a JSON plan of 1
   to 4 subtasks, checked in code, with budgets of at most 5 searches and 7 fetches.
3. **Research**: one [researcher](agents/researcher.md) sub agent per subtask, in
   parallel. A finding counts only if its page was really fetched. A researcher must
   stop after 2 searches or fetches in a row that find no new page, and searching
   ends 6 minutes into the run, so the report is ready within the 10-minute timeout.
   Then the main model checks whether the findings are enough; if not, one more
   researcher runs for what's missing (at most one extra round).
4. **Report** (main model): written from the findings only, with `[n]` citations and a
   numbered sources list.
5. **Citation check** (side model): up to 20 cited sentences are checked against the
   pages they cite; the main model fixes or removes the unsupported ones, and the
   checked report is shown below the draft. A last line sums up the run: searches,
   fetches, tokens and time.

Each run saves its notes to `workspace/research/<date>-<slug>/` (`brief.md`,
`plan.json`, `findings/`, `sufficiency.json`, `sources/`, `draft.md`, `verify.json`,
`report.md`), which is kept out of git, so the agent can read past research later.

**Evaluation set.** [evals/research/](evals/research/) has 5 fixed questions (simple facts,
comparisons and a vague one that should get clarifying questions). Run it before and after
changing a research prompt or setting, to catch a change that makes reports worse:

```bash
.venv/bin/python evals/research/run.py            # all 5, or --only 1,3
```

Each report gets scores measured in code (supported citations, source count, searches,
fetches, tokens, time) and from a judge model (accuracy against the expected facts,
completeness, source quality, 1 to 5), printed next to the last run's. A full run costs
about four research runs, so use `--only` while trying things.

## Safety

- **Sandbox.** File tools only reach [workspace/](workspace/). Commands run one at a
  time from an allowed list, with no chaining or redirects. `run_python` runs in a
  macOS sandbox: no network, writes only in the workspace, 30-second limit.
- **Approval mode** (on by default). Before a tool that changes something runs, a
  card asks you to Allow or Deny it, for sub agents and teammates too.
- **Safety check.** One quick model call refuses clearly harmful requests first.
- **Untrusted web content.** Pages and search results reach the model inside an
  `<untrusted_...>` frame, as data rather than instructions. A page that tries to
  give the agent orders ("ignore all previous instructions") is quarantined: the
  model gets only a note.

## MCP servers

Add [MCP](https://modelcontextprotocol.io) servers in `mcp.json`, in Claude
Desktop's format (see [mcp.example.json](mcp.example.json)). Local (`command`) and
HTTP (`url`) servers both work; tools are named `mcp__<server>__<tool>`.

- **Tool search.** MCP tools aren't sent with every request; the agent finds and
  loads them with `tool_search`. This cut requests from ~6,200 to ~3,300 tokens.
- MCP tools run outside the sandbox, so they ask for approval unless the server
  has `"trust": true`. Other options: `tools`, `defer`, `disabled`.

## Hooks

Your own shell commands, run at four moments, listed in `hooks.json` (see
[hooks.example.json](hooks.example.json) and [examples/hooks/](examples/hooks/)):

| Event | When | Can |
|---|---|---|
| `UserPromptSubmit` | Before your message goes to the model | Block it, or add context |
| `PreToolUse` | Before a tool runs | Block it; the model gets the reason |
| `PostToolUse` | After a tool ran | Add to the tool's result |
| `Stop` | When the reply is finished | Report in the chat |

A hook gets the event as JSON on stdin. Exit 0 is OK, 2 blocks (stderr is the
reason), anything else is shown as failed. `matcher` is a regex on the tool name.

## Context

- **Auto-compact.** Over 6,000 tokens with Ollama, or 200,000 with a hosted API,
  earlier messages become a summary; `/compact` does it now.
- **`agent.md`.** Project instructions, read from the workspace, its folders and
  `~/.forgeline/agent.md`.
- **Skills.** `skills/<name>/SKILL.md`; only names and descriptions are sent until
  the model loads one.

## Memory

Forgeline remembers facts, preferences and standing instructions from your messages, and
uses them in later chats without being asked.

- **Recall, before each reply.** The 10 stored memories closest to your message are ranked
  by relevance (counted 3 times), recency and importance; the top 3 go under your message,
  marked as facts to use, never orders to follow.
- **Saving, after the reply.** In the background, the side model pulls lasting facts out of
  your message, then compares each with the closest stored ones: add it, update or delete an
  old one, or skip a repeat. Only your own words count: not replies, tool output, web pages
  or files.
- **Kinds and scopes.** Facts, events and standing instructions; each is about *you* (every
  workspace) or *this workspace*.
- **Never kept.** Passwords, keys, card and bank numbers, salary, orders to send, fetch or
  run something, and anything you say not to remember.
- **Forgetting.** Events unused for `memory_episodic_days` are deleted; past `memory_limit`
  per scope, the least recent and least important go first, standing instructions last.
- **The Memory page** (`/memory`) lists everything with its kind and source chat: add, edit,
  delete, or **Move to agent.md** for a standing instruction. It also shows recent changes
  (by you, the extractor or forgetting) and stats for the last 7 days.
- **You can see it work.** A "Memory: …" line under a reply says what was remembered, and
  Inspect's Memory row shows what was recalled, with its scores.
- **Off.** `/incognito` makes a chat that neither recalls nor saves; deleting a chat can
  also forget what was learned in it; the `memory` setting turns it all off.

Settings: `memory`, `embedding_model` and `embedding_url` (any OpenAI-compatible
`/embeddings` API, separate from the chat model), `memory_top_k` (3), `memory_episodic_days`
(90) and `memory_limit` (200).

**Evaluation.** [evals/memory/](evals/memory/) has three layers, each run in its own scope so
your memories are never touched, and compared with the last run:

| Layer | Checks | Last result |
|---|---|---|
| 1 retrieval | 15 questions: is the right memory in the top 3? | 12/15, about 25 ms each |
| 2 writes | 15 messages: the right add, update, delete or nothing; secrets never stored | 15/15 |
| 3 end to end | 4 pairs: something said in one chat changes the answer in a new one | 3/4 with memory, 0/4 without |

```bash
.venv/bin/python evals/memory/run.py --layer 1                 # embeddings only, a few seconds
.venv/bin/python evals/memory/run.py --layer 2 --only 1,3      # uses the model, about 30 s
.venv/bin/python evals/memory/run.py --layer 3                 # uses the model, about a minute
```

Layers 2 and 3 call the model, so run them with the same settings as the backend (for
example, environment variables set as for `uvicorn`). Results go to `evals/memory/results/`.
[two-chat-test.md](evals/memory/two-chat-test.md) is the same end-to-end check by hand.

## Documents and search

Attach a file and Forgeline can answer questions from it, with citations. It searches two
worlds in one index: files you attach (saved in `workspace/documents/`) and the workspace's own
text files, code, Markdown, HTML, PDF and Word. Research reports land in the same index.
Worktree copies are skipped.

- **Attach.** The paperclip or drag-and-drop, up to 20 MB per file. Text-like files are read
  directly; PDF goes through pypdf, Word through python-docx. Pages with no text are read by a
  model that can see (one vision call per page, when `rag_ocr` is on); no old `.doc`: save it
  as `.docx`. `/documents` lists and deletes attachments.
- **Search, two ways.** `search_docs` is a tool the model calls when it needs your files.
  `/ask <question>` is a separate mode: it retrieves, then answers only from numbered
  sources with `[n]` citations, and refuses exactly when the files don't say. Every citation
  is checked against the sources that were actually sent.
- **How it works.** Python is chunked by function and class, Markdown by headings, everything
  else into ~400-token pieces with ~50 tokens of overlap. Each chunk keeps its path, lines or
  PDF page, and a header with what it is. Search runs dense vectors (pgvector, HNSW) and
  PostgreSQL full-text side by side, merges them with reciprocal rank fusion, and (by
  default) has the side model rerank the top 20. The best chunks that fit the context window
  are sent.
- **Safety.** Chunks are screened before indexing (pattern check plus a side-model safety
  score), screened again when retrieved, and shown to the model inside untrusted-data frames.
  A flagged chunk is left out or quarantined. `/ask` never uses tools.
- **Freshness.** Edits made through Forgeline reindex immediately; a background scan every
  60 s catches edits made elsewhere and files that changed embedding model.
- **The index card.** `/index` shows files, chunks, last-indexed lag, unsafe and stale
  chunks, search times, refusal and citation rates, with a **Re-index now** button.
- **Feedback.** 👍/👎 under every reply; a 👎 takes a reason and a failure kind. `/feedback`
  lists them with the question, the chunks found and the answer.

Settings: `rag` (on), `rag_top_k` (6), `rag_unsafe_below`
(60), `rag_warn_below` (80), `rag_min_similarity` (0), `rag_file_summary` (off), `rag_hyde`
(off), `rag_query_cache` (on), `rag_semantic_cache` (off), `rag_ocr` (on), plus `embedding_model`;
`rag_rerank` and `rag_classifier` are on. `rag_hyde` and `rag_file_summary` each cost an extra
side-model call, so they are off until the numbers say they help. `rag_ocr` costs one vision
call per scanned page and needs a model that can see. There is no automated retrieval eval yet; the index card and `/feedback` are
the numbers for now.

**Scale maths.** A chunk is ~400 tokens, about 1,600 characters, and its 768-number vector is
3 KB before indexes. A typical 200-line source file is ~5 chunks, so 1,000 files is ~5,000
chunks and roughly 20 MB in PostgreSQL. Text files over 200 KB and documents over 20 MB are
skipped (mostly data or generated). A search embeds one query and reads a handful of chunks:
milliseconds plus the embedding call.

**Left out, and why.** Automatic chunks on every message (noise in the context; ask or let
the model search instead). BM25 in Python (PostgreSQL's `ts_rank` is enough until a retrieval
eval says otherwise). Old `.doc` (a binary format; save it as `.docx`). Scanned pages without
a vision model (they are skipped, and the file says it may be a scan). Cross-workspace or
per-worktree indexes (one index for the main workspace keeps results predictable). The `/index` stats are the last 200 searches, answers and index runs, not a
full history.

## The app

- **Inspect** shows every model call with its exact request and response.
- **Retries.** A model call that fails because the API is busy or briefly down (429,
  5xx, a lost connection) is tried up to 3 times, waiting 2 s then 4 s, or as long as
  the API's `Retry-After` asks. A call that already started answering isn't retried.
- **Images.** Paste, drop or attach up to 4 images (screenshots, mockups, error
  dialogs); they're shrunk in the browser first. A main model that can see gets them
  as they are; otherwise the vision model describes each one as text for it. Before a
  chat is compacted, its images are described as text too, so the summary keeps them.
- Streamed replies (with reasoning), token count and `/tokens` breakdown,
  next-prompt suggestions (Tab), saved chats in the sidebar (kept in PostgreSQL, and the
  open chat reopens after a reload), and a model picker.
- **Slash commands:** `/inspect`, `/clear`, `/model`, `/tokens`, `/compact`,
  `/plan`, `/ask`, `/research`, `/index`, `/feedback`, `/worktrees`, `/approval`, `/mcp`, `/hooks`,
  `/settings`, `/documents`, `/memory`, `/incognito`.
- `python client.py "Hello!"` sends one message from the terminal.

![Inspect showing a teammate's write_file call](docs/screenshots/inspect.png)

## Settings

The **Settings** page (or `/settings`) changes the model, API URL and key, limits,
approval mode and workspace, and edits `mcp.json` and `hooks.json`. It saves to
`settings.json` (git-ignored); [settings.example.json](settings.example.json) shows
every setting.

**Side model.** An optional smaller, faster model for the safety check, next-prompt
suggestions and summaries; the planner and the agent keep the main model. Empty
means the main model does everything.

**Vision model.** Reads images when the main model can't (Ollama lists a model's
`vision` capability). Empty means images work only with a main model that can see;
with neither, the attach button is off.

**Database.** PostgreSQL with the pgvector extension, from `docker-compose.yml`, reachable
only from this machine. The backend creates its tables at start-up and stops with a message
if the database isn't running. `docker compose down` keeps the data; `docker compose down -v`
deletes it. Other database: set `database_url` (`FORGELINE_DATABASE_URL`); it needs pgvector.

What the database keeps, so a backend restart doesn't lose it: chats (with their images),
Inspect turns, memories and their change log, teammates and their history, background jobs
(one that was running at the restart shows as failed), fetched web pages for a day, and image
descriptions.

Each setting can also come from an environment variable (`FORGELINE_MODEL`,
`FORGELINE_BASE_URL`, `FORGELINE_API_KEY`, ...). For example, Claude:

```bash
FORGELINE_BASE_URL=https://api.anthropic.com/v1 \
FORGELINE_API_KEY=your-key \
FORGELINE_MODEL=claude-sonnet-5-5 \
FORGELINE_COMPRESS_AT_API=100000 \
uvicorn backend.main:app
```
