# Forgeline

**A local-first AI coding agent that remembers, researches, and shows its work.**

Forgeline is a chat app where a model reads, writes and runs code in a sandboxed
workspace. It can plan a task, delegate to other agents, search your documents with
citations, research the web, and remember what matters across chats. Every model call is
visible in **Inspect**.

![Forgeline writing a function to a file, with a suggested next prompt](docs/screenshots/chat.png)

**FastAPI · Next.js · PostgreSQL + pgvector · Ollama or any OpenAI-compatible API**

## Why Forgeline

- **You can see everything.** Inspect shows the exact request and response of every model
  call, plus memory, document searches and sub-agent steps. Nothing is a black box.
- **It remembers, but you stay in control.** Facts, preferences and standing instructions
  carry across chats. A Memory page shows every change, and incognito chats neither recall
  nor save.
- **Answers come from your files.** Ask a question and get an answer with clickable
  citations to the exact chunk. If the files don't say, it says so.
- **Research you can check.** Deep Research writes a cited report, then verifies each
  cited sentence against the pages it fetched and repairs unsupported ones.
- **Safe by default.** File access is sandboxed, changing tools ask for approval, web
  content is treated as untrusted data, and hidden instructions are quarantined.

## What it can do

| Area | What you get |
|---|---|
| **Coding agent** | Read, write, edit, move, delete, list and search files; allowlisted shell commands; sandboxed Python; retries and stop |
| **Planning & delegation** | `/plan` for multi-step work, parallel sub agents, named teammates with persistent history, background jobs, git worktrees, custom agent types |
| **Memory** | Facts, events and standing instructions, scoped to you or a workspace; background add/update/delete, forgetting, Memory page, incognito |
| **Documents & answers** | Attach PDF, Word, text, Markdown, HTML and code. Scanned PDF pages are read by a vision model. `search_docs` and `/ask` with checked citations |
| **Deep Research** | Clarifying questions, a checked plan, parallel researchers, cited report, sentence-level verification and repair, saved notes |
| **Extensibility** | MCP servers with deferred tool search, shell hooks at four events, skills, `agent.md` project instructions |
| **Images** | Paste or drop up to four images; a vision model reads them, or describes them for a text-only model |
| **Safety** | Path sandbox, approval mode, refusal check, SSRF protection and optional domain allow-list, injection scanning and quarantine, hidden-text stripping, click-to-load remote images |
| **Inspect & context** | Every model call with its request/response, purpose and retries; memory and search rows; sub-agent trees; token breakdown; auto-compaction that keeps images |
| **Everyday app** | Saved chats and pins, model picker, next-prompt suggestions, plan/sub-agent cards, Memory, Documents and Settings panels, `/index` health card, 👍/👎 feedback |
| **Runs your way** | Ollama or any OpenAI-compatible API; separate embedding endpoint; terminal client; system certificates work behind a company proxy |

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/plan.png" alt="A plan with five finished steps" /></td>
    <td width="50%"><img src="docs/screenshots/inspect.png" alt="Inspect showing a model call" /></td>
  </tr>
  <tr>
    <td><em>Plan a task, then watch the steps finish.</em></td>
    <td><em>Inspect: every request, response, memory and search.</em></td>
  </tr>
</table>

## Architecture

![Browser, FastAPI agent, model, embeddings, PostgreSQL and workspace](docs/screenshots/architecture.svg)

The browser talks to the Next.js app, which proxies to the FastAPI backend. The backend
streams replies, runs tools in the workspace, calls the chat and embedding models, and
stores chats, Inspect turns, memories, document chunks and jobs in PostgreSQL. Docker runs
only the database; the backend and frontend stay on your machine.

## Run it

Needs Python 3.12+, Node.js 20.9+, [Ollama](https://ollama.com) and
[Docker](https://www.docker.com) (for the database).

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd frontend && npm install && cd ..

OLLAMA_CONTEXT_LENGTH=8192 ollama serve
ollama pull devstral-small-2:24b
ollama pull nomic-embed-text      # memory and document search

docker compose up -d              # PostgreSQL + pgvector
uvicorn backend.main:app          # backend, :8000
cd frontend && npm run dev        # frontend, :3000
```

Open http://localhost:3000. For scanned PDFs and images, choose a model that can see,
either as the main model or as the vision model in Settings.

## Project layout

```text
backend/          FastAPI app, agent loop, tools, memory, safety
backend/rag/      Document search: parsing, chunking, index, search, /ask, OCR
frontend/app/     Next.js chat app
agents/           Custom agent types (one Markdown file each)
skills/           Bundled skills; workspace skills override
evals/            Memory and research evaluation harnesses
workspace/        The folder the tools can reach (git-ignored)
docs/             Guides and screenshots
```

`settings.json`, `mcp.json` and `hooks.json` stay local (mode 600 where they can hold a
key). The Settings page changes the model, limits, safety, memory and document options.

## Safety and privacy

File tools only reach the workspace and commands are allowlisted; `run_python` runs in a
macOS sandbox without network access. Approval mode asks before changes. Web pages, MCP
results and hook output are framed or quarantined when they look like instructions to the
agent. Skills and MCP tool descriptions are scanned before use. Remote images never load
until clicked.

Memory and document data stay in your PostgreSQL database. Memory skips secrets and
"don't remember" requests; `/incognito` disables recall and saving for a chat.

## Evaluation

- [evals/memory/](evals/memory/) — retrieval, writes and end-to-end tests.
- [evals/research/](evals/research/) — fixed research questions scored by code and a judge
  model.

## Contact

Built by [Kaisar Ahmad Najar](https://github.com/kaisarnajar). Questions, ideas, or want
to talk about the project? [Open an issue](https://github.com/kaisarnajar/forgeline/issues)
or find me on GitHub.