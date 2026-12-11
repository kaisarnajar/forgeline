# Forgeline memory layer: plan and progress

Handover note for continuing on another machine. Last updated 2026-12-11.

**Goal:** everything that today lives only in the backend's memory (Python dicts) and is worth
keeping should survive a backend restart. It's saved in **PostgreSQL**, run in **Docker**.

Long-term memory (facts carried across chats) is a **separate plan of the user's own**. It's out
of scope here, so don't add or propose it.

---

## 1. Status at a glance

| Phase | What | Status | Commit |
|---|---|---|---|
| M0 | PostgreSQL in Docker, `db.py`, `schema.sql`, tables created at start-up | ✅ done, pushed | `8fa6882` |
| M1 | Chats saved in Postgres; reloading the tab reopens the open chat | ✅ done, pushed | `6af70af` |
| M2a | Inspect history saved (newest 50 turns per chat) | ⏭ next | — |
| M2b | Teams (teammates and their history) saved | to do | — |
| M2c | Background jobs saved; unfinished ones marked failed at start-up | to do | — |
| M3a | Web page cache in Postgres | to do | — |
| M3b | Image descriptions in Postgres | to do | — |

Each row is **one small commit**. The order matters only for M2a before M2c (see M2a, step 6).
M3a and M3b are independent of everything else.

---

## 2. How we work (user's rules)

- Build one phase and test it in the **built-in browser pane**, using Claude as the model
  (launch config `forgeline-claude`, which loads `~/.forgeline/claude.env`; never print that
  key). Say plainly what was and wasn't tested.
- Before committing, the user studies the change **one function or file at a time**. Explain
  briefly, with a small example when it helps.
- "Commit" means **commit and push**. Messages are one short line, with no body and no
  `Co-Authored-By` or any other attribution. Push with:
  `git -c credential.helper= -c 'credential.https://github.com.helper=!gh auth git-credential' push origin master`
- Keep code simple and every change small enough to review by eye. Use comments only for *why*,
  one line each.
- Checks: `.venv/bin/python -c "import backend.main"` and `cd frontend && npx tsc --noEmit`.
- When asking the user a series of questions, ask them one after another; don't ask
  "shall I ask the next one?".

---

## 3. Setting up on a new machine

```bash
git pull
.venv/bin/pip install -r requirements.txt   # adds psycopg[binary]
open -a Docker                              # Docker Desktop must be running
docker compose up -d                        # starts Postgres 17 (container forgeline-db-1)
```

Then start the backend (`forgeline-claude`) and the frontend (`forgeline-frontend`) from
`.claude/launch.json`.

- **If Postgres isn't running,** the backend exits at start-up with
  `Can't reach the database (...). Start it with: docker compose up -d`.
- **To look at the data:** `docker compose exec -T db psql -U forgeline -c '\dt'` lists the
  tables, and `... -tAc "select ..."` runs a query.
- **The data lives in the `pgdata` Docker volume.** `docker compose down` keeps it;
  `docker compose down -v` deletes it.

---

## 4. Decisions (answered by the user)

1. **Database:** PostgreSQL 17, with **only the database in Docker**. The backend and frontend
   stay on the Mac, because `run_python`'s sandbox uses macOS `sandbox-exec` and Ollama needs the
   Mac's GPU. The driver is `psycopg`. The caches are Postgres tables too, so there's no Redis.
2. **Chats:** **one row per chat.** Fields are columns, and all messages go in one `messages`
   JSONB column, so a save is one upsert.
3. **Inspect history:** **saved, the newest 50 turns per chat,** with image data URLs replaced
   by a placeholder.
4. **Images in chats:** **inline** in the chat's `messages` JSONB.
5. **Unsent draft:** **not kept.** Only the open chat's id is kept, in `localStorage`.
6. **Limit on chats:** **none.** Chats stay until deleted, and deleting one removes all its rows.

Two changes from the original design, both made in M0:
- **Ids are `text`, not `uuid`.** `client.py` sends no session id, so the backend uses `"default"`.
- **No foreign keys and no `ON DELETE CASCADE`.** An Inspect turn is saved before the browser
  saves its chat, and the `"default"` session never has a chat row. So deleting a chat runs one
  `DELETE` per table, from `delete_chat` in `main.py`.

---

## 5. What's done

### M0: database setup (`8fa6882`)
- **`docker-compose.yml`:** `postgres:17`, user, password and database all `forgeline`, port
  `127.0.0.1:5432:5432` (this machine only), and the `pgdata` volume.
- **`requirements.txt`:** adds `psycopg[binary]`.
- **`backend/settings.py`:** the `database_url` setting (`FORGELINE_DATABASE_URL`), default
  `postgresql://forgeline:forgeline@localhost:5432/forgeline`, in a "Database" section, with
  `restart=True`. Also added to `settings.example.json`.
- **`backend/db.py`:**
  - `connect()` opens a new short connection for each operation, with `connect_timeout=5`. It's
    safe across threads and needs no pool. Use it in a `with` block, which commits (or rolls
    back) and closes.
  - `create_tables()` runs `schema.sql`, and raises the clear `RuntimeError` if the database
    can't be reached.
- **`backend/schema.sql`:** all 6 tables, each `CREATE TABLE IF NOT EXISTS`, so a start never
  wipes data:
  - `chats(id text PK, title, first, pinned bool default false, updated timestamptz, messages jsonb)`
  - `inspect_turns(chat_id text, turn int, data jsonb, PK(chat_id, turn))`
  - `teammates(chat_id text, name text, role, agent_type, messages jsonb, done int default 0, PK(chat_id, name))`
  - `jobs(id bigserial PK, chat_id text, tasks jsonb, status jsonb, results jsonb, done bool default false)`
  - `web_pages(url text PK, final_url, status int, text, fetched timestamptz, used timestamptz)`
  - `image_descriptions(hash text PK, description, used timestamptz)`
- **`backend/main.py`:** `lifespan` calls `db.create_tables()` first.
- **README:** Docker is listed as needed, `docker compose up -d` is in "Run it", and there's a
  Database paragraph in Settings.

### M1: chats (`6af70af`)
- **`backend/db.py`:** `connect(..., row_factory=dict_row)`, so rows come back as dicts
  (`row["title"]`).
- **`backend/chats.py`** no longer has a dict:
  - `save()` reads the old `title` and `first`. It calls `make_title()` (a side-model call, made
    outside any connection) only if the first message changed. Then it runs
    `INSERT … ON CONFLICT (id) DO UPDATE` for `title`, `first`, `updated=now()` and
    `messages=Jsonb(messages)`; `pinned` is left as it is.
  - `get(id)` returns the row or `None`.
  - `pin()` is one `UPDATE`, and `delete()` is one `DELETE`.
  - `listing()` runs `SELECT id, title, pinned … ORDER BY updated DESC`, never reading `messages`.
- **`backend/main.py`:** `saved_chat()` uses `chats.get()` (`None` becomes a 404), and
  `delete_chat()` uses `chats.delete()`.
- **`frontend/app/page.tsx`:**
  - `OPEN_CHAT_KEY = "forgeline.openChat"`.
  - One effect reads the stored id on load and runs `loadChat` then `showChat`; if that fails,
    the page stays on a fresh chat. This effect must come **before** the one that writes the id.
  - `useEffect(() => localStorage.setItem(OPEN_CHAT_KEY, sessionId), [sessionId])`.
- **Tested:**
  1. A chat with an image, pinned, survived a backend restart and a tab reload.
  2. The model still read the restored image.
  3. The title wasn't written again.
  4. An empty new chat reloads as fresh. The console shows a harmless 404 for its id.
  5. Delete removed the row.

---

## 6. Still in memory after M1 (what M2 and M3 move)

| Store | File | Keyed by | Phase |
|---|---|---|---|
| `sessions` (Inspect turns) | `main.py` | chat id | M2a |
| `teams` (`Team` with roster, queue, lock) | `team.py` | chat id | M2b |
| `jobs`, `job_ids` | `jobs.py` | chat id | M2c |
| `cache`, `cache_lock` | `web.py` | URL | M3a |
| `descriptions`, `descriptions_lock` | `images.py` | image hash | M3b |

These stay in memory on purpose; none of them can be resumed after a restart:
- `approvals.pending`, `stop.flags` (they hold `threading.Event`s, waited on by threads);
- `mcp_client.servers`, `tool_search.deferred` (rebuilt from `mcp.json`);
- `model.current_model` (already in `settings.json`);
- the per-reply state inside `agent_loop`;
- the frontend's UI state.

---

## 7. M2a: Inspect history (next commit)

**Goal:** `/inspect` and `/tokens` still work for old chats after a restart.

How Inspect works today:
- `main.sessions: dict[str, list[turn]]`.
- `new_turn(session_id, user)` (`main.py` ~line 77) builds
  `{"time": "HH:MM:SS", "user": ..., "steps": []}` and appends it.
- Model calls append steps to `turn["steps"]` while the reply runs. Each step is
  `{"request": payload, "response": [chunks], "purpose"?, "subagent"?, "retries"?}`.
- `/compact` also adds `turn["context"]`, which `/tokens` uses.
- Readers:
  - `/inspect` (combines the chunks of each step);
  - `/tokens` (`token_count.latest_request(turns)`);
  - `/suggest` (appends its call to the **last** turn's steps);
  - `delete_chat` (`sessions.pop`).

**Gotchas to handle:**
- **The running turn must stay in memory.** Inspect refreshes twice a second while a reply
  streams.
- **Some steps arrive after the turn has ended:**
  - Background sub agents (`start_subagents` → `jobs.start`) keep appending steps to that
    turn's `steps` list until they finish (`run_subagent`'s `finally: steps.extend(own)`).
  - `/suggest` appends its step after the reply ends.
  - So saving must be an **upsert**, repeated when those land.
- **Images:** a request's messages hold image parts, `{"type": "image_url", "image_url": {"url": "data:image/..."}}`.
  Replace any string starting with `data:image/` with `"(image)"` before saving.

**Steps:**
1. **New `backend/turns.py`.** It takes over the `sessions` dict as
   `live: dict[str, list[dict]]`, holding the turns of this backend run (the same memory use as
   today).
2. **`new_turn(session_id, user)`.** Moved from `main.py`. It also gives the turn a `"number"`:
   the next one after the highest in `live` and in `inspect_turns` (`SELECT max(turn)`).
3. **`save(session_id, turn)`.**
   - Upsert `inspect_turns(chat_id, turn, data)` with
     `data = Jsonb(without_images(turn))` and `ON CONFLICT (chat_id, turn) DO UPDATE SET data`.
   - Then trim the chat to the newest 50:
     `DELETE FROM inspect_turns WHERE chat_id = %s AND turn <= (SELECT max(turn) - 50 …)`.
   - Use a constant, `MAX_SAVED_TURNS = 50`.
4. **`without_images(value)`.** A small recursive copy that swaps `data:image/...` strings for
   `"(image)"`.
5. **`all_turns(session_id)`.**
   - The saved rows, ordered by `turn`, each with the live version swapped in where the numbers
     match.
   - Plus live turns not saved yet, sorted by number.
   - `/inspect`, `/tokens` and `/suggest` use it instead of `sessions.get(...)`.
6. **`save_live(session_id)`.** Re-saves this chat's live turns.
   - `jobs.run` calls it when a background job finishes, so the late sub agent steps get saved.
     `jobs.start` must pass `session_id` on to `run`.
   - Keep this hook in M2c too.
7. **`delete(session_id)`.** `live.pop(...)` and
   `DELETE FROM inspect_turns WHERE chat_id = %s`.
8. **`main.py` changes:**
   - `/chat`: add `finally: turns.save(session_id, turn)` around the body of `events()`. It runs
     on normal end, error, Stop, and a closed connection.
   - `/compact`: save the turn at the end, in a `try`/`finally` so a failure is saved too.
   - `/suggest`: `turn = all_turns(...)[-1]` if there is one. Append its step to it, then call
     `turns.save()`. This works for live turns and for turns loaded from the database.
   - `/inspect` and `/tokens`: use `turns.all_turns()`.
   - `delete_chat`: use `turns.delete()`.
   - Remove `sessions` and `new_turn` from `main.py`.
9. **Decide while building:**
   - Steps keep every raw streamed chunk in `response`. That's the simplest, and `/inspect` and
     `/tokens` combine them on read. If rows get too large, save `combine_chunks(...)` instead;
     but `/tokens` checks `response["usage"]`, so keep that working.
10. **No frontend change.** `/inspect` returns the same shape as before.

**Test in the browser (Claude):**
1. Chat with a tool call and an image, then send `/compact` once.
2. Restart the backend.
3. `/inspect` shows the old calls, with `(image)` instead of the image, and `/tokens` works.
4. Start background sub agents; once they finish, restart. Inspect still shows their steps.
5. Delete the chat. `select count(*) from inspect_turns where chat_id = '…'` returns 0.
6. For the 50 limit, set it to 2 temporarily, check only the newest 2 turns are kept, then set
   it back.

---

## 8. M2b: teams

**Goal:** teammates and their history survive a restart, so "Ada, extend your earlier work"
still works.

Today:
- `team.teams: dict[str, Team]`. A `Team` has `roster: dict[name, Teammate]`, `queue`, `lock`.
- A `Teammate` has `name`, `role`, `agent_type`, `messages` (system prompt, tasks and answers),
  `working`, `done`.
- `agent.team_tool` gets the team with `team.teams.setdefault(session_id, team.Team())`.
- `hire()` adds a teammate. `work_loop()` appends the task and the answer to `messages` and
  increments `done`.
- `delete_chat` runs `team.teams.pop(chat_id, None)`.

**Steps:**
1. **`schema.sql`:** keep hiring order with
   `ALTER TABLE teammates ADD COLUMN IF NOT EXISTS hired timestamptz NOT NULL DEFAULT now();`.
   `CREATE TABLE IF NOT EXISTS` won't change the existing table, so add this line after it.
2. **`team.py`:**
   - Keep `teams` as the **live** cache. Threads, the queue, the lock and the `working` flags
     only make sense in memory.
   - Add `get(session_id) -> Team`. If the team isn't in `teams`, build it from
     `SELECT name, role, agent_type, messages, done FROM teammates WHERE chat_id = %s ORDER BY hired`.
     Every teammate starts idle, with an empty queue.
   - `Team` keeps its `session_id`, so it can save.
   - `hire()`: `INSERT` the new teammate.
   - `work_loop()`: after each task,
     `UPDATE teammates SET messages = %s, done = %s WHERE chat_id = %s AND name = %s`.
   - Add `delete(session_id)`: `teams.pop` and `DELETE FROM teammates WHERE chat_id = %s`.
3. **`agent.py`:** `crew = team.get(session_id)`.
4. **`main.py`:** `delete_chat` calls `team.delete(chat_id)`.

**Test:**
1. "Make a team: Ada writes a stack class in stack.py."
2. Restart the backend.
3. "Team status": Ada is listed, idle, with 1 task done.
4. "Ada, add a peek method to your stack": she builds on her earlier work without re-reading it.
5. Delete the chat: its rows are gone.

---

## 9. M2c: background jobs

**Goal:** finished job reports survive a restart. A job that was running at the restart shows
as failed instead of vanishing.

Today:
- `jobs.jobs: dict[str, list[job]]` and `job_ids = count(1)`.
- `start()` builds `{"id", "tasks", "status": ["running"…], "results": [""…], "done": False}` and
  runs it in a thread.
- `run()` fills in `status` and `results` as each sub agent finishes, then sets `done = True`.
- Readers:
  - `status(session_id)` (for the `check_background` tool);
  - `/jobs` in `main.py` (id, status, done, and `report(job)` once done);
  - `delete_chat` (`jobs.jobs.pop`).
- The browser polls `/jobs`. Whether a report has been delivered is tracked in the chat's
  messages (`m.job`, `m.delivered`), which M1 already saves.

**Steps:**
1. **`jobs.start()`:**
   `INSERT INTO jobs (chat_id, tasks, status, results) … RETURNING id`, and use that id.
   `bigserial` replaces `job_ids`, so remove it.
2. **`jobs.run()`:**
   - After each sub agent: `UPDATE jobs SET status = %s, results = %s WHERE id = %s`.
   - At the end, also set `done = true`, then call `turns.save_live(session_id)`, the M2a hook.
3. **Remove the `jobs` dict.**
   - Add `listing(session_id)`, which reads rows `ORDER BY id`.
   - `status()` reads the same rows.
   - `/jobs` uses `jobs.listing()`. `report()` takes a row dict with the same keys.
4. **Add `fail_unfinished()`**, called in `lifespan` right after `db.create_tables()`.
   - For rows with `done = false`, turn every `"running"` status into `"failed"` (in Python) and
     set `done = true`.
   - Their report then says "Not finished." for those sub agents, and is delivered as usual.
5. **`delete_chat`:** `jobs.delete(chat_id)`, which runs `DELETE FROM jobs WHERE chat_id = %s`.

**Test:**
1. "Use sub agents in parallel to explain bubble_sort.py and fibonacci.py." The report arrives
   as before.
2. Start another job and restart the backend while it runs. After a reload, the job shows as
   failed and its "Not finished." report is delivered.
3. `check_background` works.
4. Delete the chat: its rows are gone.

---

## 10. M3a: web page cache

**Goal:** a page fetched before a restart comes from the cache for up to a day.

Today (`web.py`):
- `cache: OrderedDict[url, page]` with `cache_lock`. A page is
  `{"url": final_url, "status", "text", "fetched": epoch float}`.
- `cached_page(url)` returns the page if it's less than a day old (`CACHE_SECONDS`), and marks
  it recently used.
- `remember(url, page)` stores only 2xx pages, under **both** the asked URL and the final URL,
  and keeps at most `MAX_CACHED_PAGES = 500`, dropping the least recently used.
- **`research.py` also calls `web.cached_page()`.** It uses it to check that a researcher
  really fetched a page, and reads `page["text"]` and `page["fetched"]`. Keep the return shape
  exactly the same.

**Steps:**
1. **`cached_page(url)`:** one statement that also marks the page as used:
   ```sql
   UPDATE web_pages SET used = now()
   WHERE url = %s AND fetched > now() - interval '1 day'
   RETURNING final_url AS url, status, text, extract(epoch FROM fetched)::float AS fetched
   ```
   Build the interval from `CACHE_SECONDS`, or keep the `'1 day'` literal with a comment.
2. **`remember(url, page)`:**
   - Upsert a row for each key in `{url, page["url"]}`, with `fetched = to_timestamp(%s)` and
     `used = now()`.
   - Then trim:
     `DELETE FROM web_pages WHERE url IN (SELECT url FROM web_pages ORDER BY used DESC OFFSET 500)`.
   - Also delete rows older than a day, so expired pages don't pile up.
3. **Remove** `cache`, `cache_lock`, the `OrderedDict` import, and the `threading` import if
   nothing else uses it. Postgres handles concurrent access.
4. **`fetch_url()`** is unchanged. Its "(from the cache, fetched at HH:MM)" line still works,
   because `fetched` is still an epoch float.

**Test:**
1. "Fetch https://www.python.org and tell me the latest release."
2. Restart and ask again. The tool result says "from the cache".
3. Run a short `/research` to check that research still accepts findings.

---

## 11. M3b: image descriptions

**Goal:** an image described before a restart isn't sent to the vision model again.

Today (`images.py`):
- `descriptions: OrderedDict[hash, text]` with `descriptions_lock`, keeping at most
  `MAX_DESCRIPTIONS = 200` (least recently used out).
- `describe(url, who, steps)` hashes the data URL with sha256. A hit returns the saved text and
  marks it used. A miss calls the vision model **outside the lock**, then stores the result
  unless it's empty.

**Steps:**
1. **Hit:** one statement:
   `UPDATE image_descriptions SET used = now() WHERE hash = %s RETURNING description`.
2. **Miss:** call the model **outside any connection** (it takes seconds). Then run
   `INSERT … ON CONFLICT (hash) DO UPDATE SET description = EXCLUDED.description, used = now()`,
   and trim:
   `DELETE FROM image_descriptions WHERE hash IN (SELECT hash FROM image_descriptions ORDER BY used DESC OFFSET 200)`.
3. **Remove** `descriptions`, `descriptions_lock`, and the `OrderedDict` and `threading` imports.
4. **Keep** "an empty description isn't saved, so it's tried again".

**Test:** this needs a main model that **can't** see, plus a vision model in Settings. For
example, an Ollama text model as main and a vision model such as `qwen2.5vl` or `llava` as the
vision model.
1. Send an image. Inspect shows one "Image description call".
2. Restart and send the same image again. There's no second description call.

---

## 12. When all phases are done

- Update the README.
  - "Saved chats in the sidebar (in memory for now)" should become "saved in PostgreSQL".
  - List what's saved: chats, Inspect (50 turns), teams, finished jobs, web cache, image
    descriptions.
- The design PDF `docs/forgeline-memory-layer.pdf` is local only, because `docs/` is
  git-ignored. This file replaces it.
