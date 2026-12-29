"""Forgeline backend: the HTTP endpoints; the work happens in the modules they call."""

import json
from contextlib import asynccontextmanager
from functools import partial

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend import (
    approvals, chats, db, feedback, forgetting, hooks, images, jobs, mcp_client, memories, model, recall, remember,
    research, settings, skills, team, turns, voice,
)
from backend.rag import ask as ask_docs
from backend.rag import documents
from backend.rag import events as rag_events
from backend.rag import index as doc_index
from backend.rag import stats as index_stats
from backend.agent import MAIN_SCHEMAS, agent_loop, reload_mcp
from backend.compaction import auto_compact, compact, kept_from, summary_message
from backend.model import combine_chunks, count_tokens, list_models, switch_model
from backend.plan import plan_and_execute
from backend.safety import refusal
from backend.stop import new_flag, request_stop
from backend.suggest import suggest_next
from backend.system_prompt import AGENT_FILE, USER_AGENT_FILE, add_to_agent_file, build_system_prompt
from backend.token_count import breakdown, latest_request
from backend.workspace import WORKSPACE, safe_path
from backend.worktrees import all_worktrees


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.create_tables()  # fails here, not in the middle of a chat, if the database isn't running
    jobs.fail_unfinished()  # jobs left running have no worker any more
    forgetting.forget_daily()
    documents.sweep_pending()
    doc_index.start_indexing()
    yield
    mcp_client.close()  # stops the stdio MCP servers along with the backend


app = FastAPI(title="Forgeline", lifespan=lifespan)

INDEX_LOG_SIZE = 50  # files the Documents panel's indexing log shows


class Message(BaseModel):
    role: str  # "system" (an earlier summary), "user" or "assistant"
    content: str
    images: list[str] = []  # data URLs, on a user message


class ChatRequest(BaseModel):
    messages: list[Message]
    session_id: str = "default"
    plan: bool = False  # /plan: always plan, instead of letting the planner decide
    research: bool = False  # /research: a deep research run instead of a normal reply
    ask: bool = False  # /ask: answer only from the indexed documents, with citations
    notification: bool = False  # the last message is a finished job's report: no planning
    approval: bool = False  # approval mode: tools that change things wait for the user
    incognito: bool = False  # nothing is recalled from memory or saved to it
    pending_documents: list[str] = []  # attached files held until this message gets past the hooks


class ModelChoice(BaseModel):
    name: str


class SavedChat(BaseModel):
    messages: list[dict]


class StopRequest(BaseModel):
    session_id: str


class FeedbackRequest(BaseModel):
    chat_id: str
    turn: int | None = None
    rating: int  # 1 for 👍, -1 for 👎, 0 to take the rating back
    question: str
    answer: str


class Pin(BaseModel):
    pinned: bool


class ApprovalAnswer(BaseModel):
    session_id: str
    id: int
    allowed: bool


class NewMemory(BaseModel):
    text: str
    category: str
    scope: str
    importance: float = 0.5


class MemoryEdit(BaseModel):
    text: str


def event(data: dict) -> str:
    return f"data: {json.dumps(data)}\n\n"


@app.post("/chat")
def chat(request: ChatRequest) -> StreamingResponse:
    messages = [{"role": "system", "content": build_system_prompt()}]
    messages += [m.model_dump() for m in request.messages]
    turn = turns.new_turn(request.session_id, request.messages[-1].content)
    stop = new_flag(request.session_id)
    ask = partial(approvals.ask, request.session_id, stop) if request.approval else None

    # A finished background job's report is ours, not the user's: no user hooks, safety check or planning.
    from_user = not request.notification

    def send(data: dict) -> str:
        """One stream event; a hook's result is also kept in the turn, so Inspect shows it."""
        if "hook" in data:
            turn["hooks"].append(data["hook"])
        return event(data)

    def events():
        try:
            yield event({"turn": turn["number"]})  # feedback and the Inspect panel point at it
            images.prepare(messages, turn["steps"])
            if from_user:
                blocked, context, notes = hooks.user_prompt_submit(messages[-1]["content"], request.session_id)
                yield from (send({"hook": n}) for n in notes)
                if blocked:
                    return
                if context:
                    messages[-1]["content"] += f"\n\n[Added by a hook]\n{context}"
                attached = attach_documents(request.pending_documents, messages[-1])
                if attached:
                    yield event({"documents": attached})
            summary, kept = auto_compact(messages, turn["steps"])
            if summary:
                yield event({"summary": summary, "kept": kept})
            if from_user:
                refused = refusal(messages[-1]["content"], turn["steps"])
                if refused:
                    yield event({"text": refused})
                    return
                if request.ask:
                    history = [m.model_dump() for m in request.messages[-7:-1]]
                    loop = ask_docs.run(messages[-1]["content"], turn["steps"], history)
                elif request.research:
                    loop = research.run(messages, turn["steps"], stop, ask)
                else:
                    if not request.incognito:  # only here: sub agents, teammates and researchers get no memory
                        note = recall.add_to_message(messages[-1], request.messages[-1].content, turn)
                        if note:
                            yield event({"note": note})
                    loop = plan_and_execute(
                        messages, turn["steps"], request.plan, request.session_id, stop, ask, memory=not request.incognito
                    )
            else:
                loop = agent_loop(
                    messages, turn["steps"], session_id=request.session_id, stop=stop, ask=ask, memory=not request.incognito
                )
            for data in loop:
                yield send(data)
            if not stop.is_set():  # the reply finished, rather than being stopped
                yield from (send({"hook": n}) for n in hooks.stop(request.session_id))
                if from_user and not request.incognito:  # only the user's own words become memories
                    history = [m.model_dump() for m in request.messages]
                    if remember.remember_later(history, request.session_id, turn):
                        yield event({"memory_turn": turn["number"]})
        except httpx.HTTPError as error:
            yield event({"error": f"Model request failed: {error}"})
        finally:  # also when the reply is stopped or the browser goes away
            turns.save(request.session_id, turn)

    # "no-transform" stops the Next.js proxy from gzipping, which buffers the stream until the end.
    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform"},
    )


@app.websocket("/voice")
async def voice_input(browser: WebSocket) -> None:
    await voice.transcribe(browser)


@app.post("/stop")
def stop_reply(request: StopRequest) -> dict:
    return {"stopped": request_stop(request.session_id)}


@app.get("/approvals")
def list_approvals(session_id: str = "default") -> list[dict]:
    return approvals.listing(session_id)


@app.post("/approve")
def answer_approval(answer: ApprovalAnswer) -> dict:
    return {"ok": approvals.answer(answer.session_id, answer.id, answer.allowed)}


@app.post("/compact")
def compact_chat(request: ChatRequest) -> dict:
    conversation = [m.model_dump() for m in request.messages]
    if not conversation:
        raise HTTPException(status_code=400, detail="Nothing to compact yet: send a message first.")
    turn = turns.new_turn(request.session_id, "/compact")
    try:
        return compact_turn(conversation, turn)
    finally:  # a failed compaction is saved too, so Inspect shows why
        turns.save(request.session_id, turn)


def compact_turn(conversation: list[dict], turn: dict) -> dict:
    try:
        summary, kept = compact(conversation, turn["steps"])
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not compact: {error}")
    if not summary:
        raise HTTPException(status_code=502, detail="Could not compact: the model wrote an empty summary.")

    # What the next request will start with, so /tokens describes the compacted chat.
    turn["context"] = {
        "messages": [
            {"role": "system", "content": build_system_prompt()},
            summary_message(summary),
            *(conversation[kept_from(conversation):] if kept else []),
        ],
        "tools": MAIN_SCHEMAS,
    }
    try:
        tokens = count_tokens(turn["context"]["messages"], MAIN_SCHEMAS)
    except (httpx.HTTPError, KeyError):
        tokens = None  # only the token count is unknown; the compaction itself worked
    return {"summary": summary, "kept": kept, "tokens": tokens}


@app.post("/suggest")
def suggest(request: ChatRequest) -> dict:
    conversation = [m.model_dump() for m in request.messages]
    # Shown in Inspect under the turn it follows.
    latest = (turns.all_turns(request.session_id) or [None])[-1]
    try:
        return {"suggestion": suggest_next(conversation, latest["steps"] if latest else []) if conversation else ""}
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not suggest: {error}")
    finally:
        if latest:
            turns.save(request.session_id, latest)


@app.get("/inspect")
def inspect(session_id: str = "default") -> list[dict]:
    return [
        {
            "time": turn["time"],
            "user": turn["user"],
            "steps": [
                {
                    "request": step["request"],
                    "response": combine_chunks(step["response"]),
                    "retries": step.get("retries", []),  # failed tries before this one worked
                    "purpose": step.get("purpose", "agent"),
                    "subagent": step.get("subagent"),  # its number; None for the main agent
                    "at": step.get("at"),  # when it happened, so Inspect can order searches among calls
                }
                for step in turn["steps"]
            ],
            "memories": turn.get("memories", []),
            "recall_ms": turn.get("recall_ms"),
            "memory_changes": turn.get("memory_changes", []),
            "memories_left_out": turn.get("memories_left_out", []),
            "searches": turn.get("searches", []),
            "hooks": turn.get("hooks", []),
        }
        for turn in turns.all_turns(session_id)
    ]


@app.get("/chats")
def list_chats() -> list[dict]:
    return chats.listing()


def saved_chat(chat_id: str) -> dict:
    chat = chats.get(chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="No such chat.")
    return chat


@app.get("/chats/{chat_id}")
def get_chat(chat_id: str) -> dict:
    return saved_chat(chat_id)


@app.put("/chats/{chat_id}")
def save_chat(chat_id: str, chat: SavedChat) -> dict:
    chats.save(chat_id, chat.messages)
    return {"ok": True}


@app.put("/chats/{chat_id}/pin")
def pin_chat(chat_id: str, pin: Pin) -> dict:
    saved_chat(chat_id)
    chats.pin(chat_id, pin.pinned)
    return {"ok": True}


@app.delete("/chats/{chat_id}")
def delete_chat(chat_id: str, forget: bool = False) -> dict:
    forgotten = memories.delete_from_chat(memory_scopes(None), chat_id, "user") if forget else 0
    chats.delete(chat_id)
    turns.delete(chat_id)
    jobs.delete(chat_id)
    team.delete(chat_id)
    approvals.deny_all(chat_id)
    return {"ok": True, "forgotten": forgotten}


@app.get("/memory/changes")
def memory_changes(session_id: str, turn: int) -> dict:
    return remember.changes_for(session_id, turn)


def memory_scopes(scope: str | None) -> list[str]:
    """The real scope names for "user", "workspace", or both when not given."""
    user, workspace = memories.current_scopes()
    choices = {None: [user, workspace], "user": [user], "workspace": [workspace]}
    if scope not in choices:
        raise HTTPException(status_code=400, detail="scope must be user or workspace")
    return choices[scope]


def memory_text(text: str) -> str:
    text = text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="The memory can't be empty.")
    kind = remember.secret_kind(text)
    if kind:  # memories go into prompts sent to the model API, whoever adds them
        raise HTTPException(status_code=400, detail=f"That looks like a {kind}: secrets aren't kept in memory.")
    return text


def no_embeddings() -> HTTPException:
    url = settings.get("embedding_url")
    return HTTPException(status_code=503, detail=f"Can't reach the embedding model at {url}, so nothing was saved.")


@app.get("/memory/stats")
def memory_stats() -> dict:
    return memories.stats(memory_scopes(None))


@app.get("/memory/events")
def memory_events(limit: int = 50) -> list[dict]:
    return memories.recent_events(memory_scopes(None), min(max(limit, 1), 500))


@app.get("/memories")
def list_memories(scope: str | None = None, category: str | None = None) -> list[dict]:
    return memories.listing(memory_scopes(scope), category)


@app.get("/documents")
def list_documents() -> list[dict]:
    return documents.listing()


@app.post("/feedback")
def save_feedback(request: FeedbackRequest) -> dict:
    try:
        return feedback.save(request.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.get("/feedback")
def feedback_list() -> list[dict]:
    return feedback.listing()


@app.get("/index")
def index_card() -> dict:
    return index_stats.stats()


@app.post("/index")
def index_reindex() -> dict:
    return index_stats.reindex()


@app.get("/index/files")
def index_files() -> list[dict]:
    return index_stats.indexed_files()


@app.get("/index/chunks")
def index_chunks(path: str) -> list[dict]:
    return index_stats.chunks_of(path)


@app.get("/index/log")
def index_log() -> list[dict]:
    return rag_events.recent("file", INDEX_LOG_SIZE)


@app.get("/index/status")
def index_status() -> dict:
    return doc_index.index_status


@app.delete("/documents/{name}")
def delete_document(name: str) -> dict:
    try:
        documents.delete(name)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error))
    return {"deleted": name}


@app.post("/documents")
async def attach_document(name: str, request: Request) -> dict:
    data = await request.body()  # the raw file, so no form-parsing library is needed
    try:
        return documents.save(name, data)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.delete("/documents/pending/{pending_id}")
def discard_document(pending_id: str) -> dict:
    documents.discard(pending_id)
    return {"discarded": pending_id}


@app.post("/memories")
def add_memory(new: NewMemory) -> dict:
    [scope] = memory_scopes(new.scope)
    if new.category not in remember.CATEGORIES:
        raise HTTPException(status_code=400, detail=f"category must be one of {', '.join(remember.CATEGORIES)}")
    if not 0 <= new.importance <= 1:
        raise HTTPException(status_code=400, detail="importance must be between 0 and 1")
    text = memory_text(new.text)
    try:
        return {"id": memories.add(scope, new.category, text, new.importance, "user")}
    except httpx.HTTPError:
        raise no_embeddings()


@app.put("/memories/{memory_id}")
def edit_memory(memory_id: int, edit: MemoryEdit) -> dict:
    text = memory_text(edit.text)
    try:
        found = memories.update(memory_scopes(None), memory_id, text, "user")
    except httpx.HTTPError:
        raise no_embeddings()
    if not found:
        raise HTTPException(status_code=404, detail="No such memory.")
    return {"ok": True}


@app.delete("/memories/{memory_id}")
def delete_memory(memory_id: int) -> dict:
    if not memories.delete(memory_scopes(None), memory_id, "user"):
        raise HTTPException(status_code=404, detail="No such memory.")
    return {"ok": True}


@app.post("/memories/{memory_id}/to-agent-md")
def move_to_agent_file(memory_id: int) -> dict:
    """Make a standing instruction apply to every message, by moving it from memory to agent.md."""
    memory = memories.get(memory_scopes(None), memory_id)
    if memory is None:
        raise HTTPException(status_code=404, detail="No such memory.")
    if memory["category"] != "procedural":
        raise HTTPException(status_code=400, detail="Only standing instructions can move to agent.md.")
    if memories.gives_orders(memory["text"]):  # agent.md is in the system prompt, so an order there runs every time
        raise HTTPException(status_code=400, detail="This memory tells Forgeline to act, so it can't move to agent.md.")
    try:
        file = USER_AGENT_FILE if memory["scope"] == "user" else safe_path(AGENT_FILE)
        added = add_to_agent_file(file, memory["text"])
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=500, detail=f"Could not write agent.md: {error}")
    memories.delete(memory_scopes(None), memory_id, "user")
    return {"file": "~/.forgeline/agent.md" if memory["scope"] == "user" else "workspace/agent.md", "added": added}


@app.delete("/memories")
def delete_all_memories(scope: str | None = None) -> dict:
    return {"deleted": memories.delete_all(memory_scopes(scope), "user")}


@app.get("/jobs")
def list_jobs(session_id: str = "default") -> list[dict]:
    return [
        {
            "id": job["id"],
            "status": job["status"],
            "done": job["done"],
            "report": jobs.report(job) if job["done"] else None,
        }
        for job in jobs.listing(session_id)
    ]


@app.get("/worktrees")
def worktrees() -> dict:
    try:
        return {"text": all_worktrees()}
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=502, detail=f"Could not list worktrees: {error}")


@app.get("/mcp")
def mcp_servers() -> dict:
    return {"text": mcp_client.status_text(), "servers": mcp_client.status_list()}


@app.get("/hooks")
def hook_list() -> dict:
    return {"text": hooks.status_text()}


@app.get("/tokens")
def tokens(session_id: str = "default") -> dict:
    request, step = latest_request(turns.all_turns(session_id))
    if request is None:
        raise HTTPException(status_code=404, detail="No model calls in this chat yet.")
    reply_tokens = None
    if step is not None:
        response = combine_chunks(step["response"])
        if not response or not response.get("usage"):  # usage only comes in the last chunk
            raise HTTPException(status_code=409, detail="The latest reply hasn't finished yet.")
        reply_tokens = response["usage"]["completion_tokens"]

    try:
        parts = breakdown(request["messages"], request.get("tools", []))
    except (httpx.HTTPError, KeyError) as error:
        raise HTTPException(status_code=502, detail=f"Could not count tokens: {error}")
    if reply_tokens is not None:
        parts["Reply"] = reply_tokens

    return {
        "parts": [{"label": label, "tokens": count} for label, count in parts.items()],
        "total": sum(parts.values()),
    }


def attach_documents(pending_ids: list[str], message: dict) -> list[dict]:
    """Move the message's held files into documents/, start indexing them, and tell the model their paths."""
    attached = []
    for path in documents.send(pending_ids):
        doc_index.refresh(path)
        attached.append({"name": path.name, "path": str(path.relative_to(WORKSPACE))})
    if attached:
        message["content"] += "\n\nAttached: " + ", ".join(document["path"] for document in attached)
    return attached


@app.get("/models")
def models() -> dict:
    try:
        available = list_models()
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not list models: {error}")
    return {"current": model.current_model, "models": available, "images": bool(images.reader())}


@app.post("/model")
def set_model(choice: ModelChoice) -> dict:
    try:
        switch_model(choice.name)
    except httpx.HTTPError as error:
        raise HTTPException(status_code=502, detail=f"Could not switch model: {error}")
    settings.save({"model": choice.name})  # so the next start, and the settings page, use it too
    return {"current": model.current_model, "images": bool(images.reader())}


class SettingsChange(BaseModel):
    values: dict  # only the changed settings; an unchanged API key isn't sent


class ConfigText(BaseModel):
    config: str  # the whole file; empty removes it


def config_file(path) -> str:
    try:
        return path.read_text()
    except OSError:
        return ""


def available_models() -> list[str]:
    try:
        return list_models()
    except httpx.HTTPError:
        return []  # then any model name is taken


def settings_page() -> dict:
    models = available_models()
    return {
        "settings": settings.listing({"workspace": str(WORKSPACE)}),
        "models": models,
        "images": bool(images.reader()),  # whether some model here can read images
        "mcp": {"file": mcp_client.CONFIG_FILE.name, "config": config_file(mcp_client.CONFIG_FILE),
                "status": mcp_client.status_text(), "servers": mcp_client.status_list()},
        "hooks": {"file": hooks.CONFIG_FILE.name, "config": config_file(hooks.CONFIG_FILE),
                  "status": hooks.status_text()},
        "skills": {"status": skills.status_text()},
    }


@app.get("/settings")
def get_settings() -> dict:
    return settings_page()


@app.put("/settings")
def put_settings(change: SettingsChange) -> dict:
    """Check and save the changed settings; most apply at once. Errors come back by setting."""
    values = dict(change.values)
    if not str(values.get("api_key", "x")).strip():
        values.pop("api_key")  # an empty key field means "keep the current key"
    picked = {key: str(values.get(key, "")).strip() for key in ("side_model", "vision_model")}
    models = available_models() if any(picked.values()) else []
    wrong = {
        key: "isn't one of the available models" for key, name in picked.items() if models and name not in models + [""]
    }
    if wrong:
        return {"errors": wrong, **settings_page()}
    new_model = values.get("model")
    embedding = (settings.get("embedding_model"), settings.get("embedding_url"))
    errors = settings.save({k: v for k, v in values.items() if k != "model"})
    if not errors and embedding != (settings.get("embedding_model"), settings.get("embedding_url")):
        forgetting.reembed_later()
    if not errors and new_model and new_model != model.current_model:
        try:
            switch_model(str(new_model))  # loads it in Ollama, like /model
            settings.save({"model": str(new_model)})
        except httpx.HTTPError as error:
            errors["model"] = f"couldn't switch to it: {error}"
    return {"errors": errors, **settings_page()}


def save_config(path, text: str, check) -> None:
    """Save mcp.json or hooks.json if `check` accepts it (400 with the reason if not); empty removes it."""
    if not text.strip():
        path.unlink(missing_ok=True)
        return
    try:
        check(json.loads(text))
    except json.JSONDecodeError as error:
        raise HTTPException(status_code=400, detail=f"Not valid JSON: {error}")
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    path.write_text(text if text.endswith("\n") else text + "\n")


@app.put("/settings/mcp")
def put_mcp_config(body: ConfigText) -> dict:
    """Save mcp.json; the servers change on Reconnect."""
    save_config(mcp_client.CONFIG_FILE, body.config, mcp_client.check_config)
    return settings_page()


@app.post("/mcp/reconnect")
def reconnect_mcp() -> dict:
    """Disconnect every MCP server and connect again from mcp.json, without a restart."""
    reload_mcp()
    return settings_page()


@app.put("/settings/hooks")
def put_hooks_config(body: ConfigText) -> dict:
    """Save hooks.json; hooks read it on every event, so this applies at once."""
    save_config(hooks.CONFIG_FILE, body.config, hooks.check_config)
    return settings_page()
