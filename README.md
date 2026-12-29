# Forgeline

**An AI coding agent that remembers, researches, and shows its work.**

FastAPI · Next.js · PostgreSQL + pgvector · Ollama or any OpenAI-compatible API

<img src="docs/screenshots/chat.png" alt="Forgeline planning a task, writing code and running its tests" width="900" />

## What is Forgeline?

Forgeline is a chat app where an AI agent reads, writes and runs code in a sandboxed
workspace. It plans multi-step work, answers from your documents with citations, researches
the web with checked sources, and remembers what matters across chats. Every model call is
open to inspect, so nothing is a black box.

## Highlights

<table>
  <tr>
    <td width="50%"><b>See everything</b><br>Inspect shows the exact request and response of every model call.</td>
    <td width="50%"><b>Remembers you</b><br>Preferences, facts and instructions carry across chats, and you can edit them.</td>
  </tr>
  <tr>
    <td width="50%"><b>Answers from your files</b><br>Clickable citations to the exact passage, or "I don't know".</td>
    <td width="50%"><b>Research you can trust</b><br>Cited reports where every sentence is checked against its source.</td>
  </tr>
  <tr>
    <td width="50%"><b>Plans and sub-agents</b><br>Breaks work into steps and runs helpers in parallel.</td>
    <td width="50%"><b>Safe by default</b><br>Sandboxed files, approvals, and defences against prompt injection.</td>
  </tr>
</table>

## What it can do

<img src="docs/screenshots/features.svg" alt="Forgeline's features in eight groups around the app" width="900" />

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/inspect.png" alt="Inspect showing a tool call and its result" /></td>
    <td width="50%"><img src="docs/screenshots/citations.png" alt="An answer with citations to a document" /></td>
  </tr>
  <tr>
    <td><em>Inspect: every call, tool and result.</em></td>
    <td><em>Answers cited to your documents.</em></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/research.png" alt="A Deep Research report with checked citations" /></td>
    <td><img src="docs/screenshots/memory.png" alt="The Memory page with instructions and facts" /></td>
  </tr>
  <tr>
    <td><em>Deep Research: sources checked sentence by sentence.</em></td>
    <td><em>Memory you can see and edit.</em></td>
  </tr>
</table>

<details>
<summary><b>Coding agent</b></summary>

- Read, write, edit, move, delete, list and search files in the workspace
- Allowlisted shell commands, and Python that runs in a sandbox without network access
- Web search and page fetch
- Retries, a Stop button, and auto-compaction that keeps long chats going
</details>

<details>
<summary><b>Plans and sub-agents</b></summary>

- `/plan` breaks a task into steps and shows them live
- Parallel sub-agents, named teammates with their own history, and background jobs
- Git worktrees and custom agent types (one Markdown file each)
</details>

<details>
<summary><b>Long-term memory</b></summary>

- Facts, events and standing instructions, kept for you or for one workspace
- Adds, updates and forgets memories in the background, and skips secrets
- A Memory page with every change, and incognito chats that neither recall nor save
</details>

<details>
<summary><b>Documents and images</b></summary>

- Attach PDF, Word, text, Markdown, HTML and code; scanned pages are read by a vision model
- `search_docs` and `/ask` answer with citations that are checked against the source
- Paste or drop up to four images; a vision model reads them
</details>

<details>
<summary><b>Deep Research</b></summary>

- Clarifying questions, then a plan, then parallel web researchers
- A cited report where each sentence is checked against the pages fetched, and fixed if it isn't supported
- Saved research notes
</details>

<details>
<summary><b>Open and extensible</b></summary>

- MCP servers, with tool search so large servers don't fill the context
- Shell hooks at four agent events, skills, and `agent.md` project instructions
- Ollama or any OpenAI-compatible API, a separate embedding endpoint, and a terminal client
- Works behind a company proxy using system certificates
</details>

<details>
<summary><b>Safe by default</b></summary>

- File tools only reach the workspace; approval mode asks before changes
- SSRF protection and an optional domain allow-list for the web
- Web pages, MCP results and hook output are scanned for hidden instructions and quarantined
- Skills and MCP tool descriptions are checked before use; remote images load only on click
</details>

<details>
<summary><b>Inspect and quality</b></summary>

- Every model call with its request, response, purpose and retries
- Memory and document-search rows, sub-agent trees, and a token breakdown
- Thumbs up or down on answers, and eval harnesses for [memory](evals/memory/) and [research](evals/research/)
</details>

<details>
<summary><b>A polished app</b></summary>

- Saved, pinned and searchable chats with a resizable sidebar
- Light, dark or system theme; works on phones
- Voice input: speak, and your words appear in the message box (needs a [Deepgram](https://deepgram.com) key)
- Keyboard shortcuts (press <kbd>?</kbd>), screen-reader support and reduced motion
- Model picker, next-prompt suggestions, and Settings for models, limits, safety and MCP servers
</details>

## Quick start

You need Python 3.12 or newer, Node.js 20.9 or newer, [Ollama](https://ollama.com) and
[Docker](https://www.docker.com).

**1. Get the code and install it:**

```bash
git clone https://github.com/kaisarnajar/forgeline.git
cd forgeline
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cd frontend && npm install && cd ..
```

**2. Start Ollama** in its own terminal, if it isn't running yet:

```bash
OLLAMA_CONTEXT_LENGTH=8192 ollama serve
```

**3. Get the models and start the database:**

```bash
ollama pull devstral-small-2:24b && ollama pull nomic-embed-text
docker compose up -d
```

**4. Start the backend** (port 8000):

```bash
uvicorn backend.main:app
```

**5. Start the app** in another terminal, from the same folder (port 3000):

```bash
cd frontend
npm run dev
```

**6.** Open http://localhost:3000. To use another model or a hosted API, change it in Settings.

**Optional:** for voice input, add a Deepgram API key in Settings → Voice. A microphone button then
appears next to the message box.

## How it works

The browser talks to the Next.js app, which forwards requests to the FastAPI backend. The
backend streams replies, runs tools in `workspace/`, calls the chat and embedding models,
and stores chats, memories, document chunks and Inspect history in PostgreSQL. Docker runs
only the database.

## Results

The [memory evaluation](evals/memory/) uses small test sets that we wrote ourselves. We ran it on our own
computer on 14 December 2026:

| Question | Result |
| --- | --- |
| Does it find the right memory? | 12 of 15 |
| Does it add, update or skip a fact correctly? | 15 of 15, and 14 of 15 in a second run |

## Known limits

- **No sign-in:** run it on your own computer, and do not put it on the internet as it is.
- **Memory can miss:** in our test, it did not find the right memory for 3 of 15 questions.
- **Local models need a strong computer:** the default model has 24 billion parameters. A smaller model or
  a hosted API works too, but the quality of the answers depends on it.
- **Voice input uses Deepgram:** while the microphone is on, your voice goes to Deepgram, which charges for it.
  Forgeline does not save the sound. It understands English only.
- **Python runs only on macOS:** the tool that runs Python code needs the sandbox of macOS.

## Project files

```text
backend/          FastAPI app, agent loop, tools, memory, safety
backend/rag/      Document search: parsing, chunking, index, /ask, OCR
frontend/app/     Next.js chat app
agents/, skills/  Custom agent types and bundled skills
evals/            Memory and research evaluations
workspace/        The only folder the tools can reach
```

## License

[MIT](LICENSE)

## Let's talk

I'm **Kaisar Ahmad Najar**, and I built Forgeline end to end: the agent, memory, document
search, research and the app. If you're building an AI product and want someone who can
take it from idea to a working, safe, well-tested app, I'd love to hear from you.

**[Open an issue](https://github.com/kaisarnajar/forgeline/issues)** or find me on
**[GitHub](https://github.com/kaisarnajar)**.
