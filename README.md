# Forgeline

Forgeline is an AI coding agent.

## Status

Early development. Right now Forgeline is a small chat app: a Next.js
frontend talks to a FastAPI backend, and the backend talks to the model.

```
frontend (Next.js, :3000)  -->  backend (FastAPI, :8000)  -->  model (Ollama, Groq, OpenRouter, ...)
client.py (terminal)       -->
```

## Project structure

```
backend/
  main.py           FastAPI app with the /chat endpoint
  model.py          Sends the conversation to the model
frontend/           Next.js (React + TypeScript) app
  app/layout.tsx    Page shell
  app/page.tsx      Chat page
  app/globals.css   Styles
  next.config.ts    Forwards /chat to the backend
client.py           Terminal client for quick tests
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
| `FORGELINE_MODEL` | `devstral-small-2:24b` |

For example, to use Groq:

```bash
FORGELINE_BASE_URL=https://api.groq.com/openai/v1 \
FORGELINE_API_KEY=your-key \
FORGELINE_MODEL=some-groq-model \
uvicorn backend.main:app
```

## Repository

https://github.com/kaisarnajar/forgeline
