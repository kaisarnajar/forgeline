-- Forgeline's saved data. Run at every start: IF NOT EXISTS keeps what's already there.
-- Ids are text, not uuid: the terminal client uses the session id "default".

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS chats (
    id text PRIMARY KEY,
    title text NOT NULL,
    first text NOT NULL,
    pinned boolean NOT NULL DEFAULT false,
    updated timestamptz NOT NULL,
    messages jsonb NOT NULL
);

-- No foreign key to chats: a turn ends before the browser saves its chat.
CREATE TABLE IF NOT EXISTS inspect_turns (
    chat_id text NOT NULL,
    turn integer NOT NULL,
    data jsonb NOT NULL,
    PRIMARY KEY (chat_id, turn)
);

CREATE TABLE IF NOT EXISTS teammates (
    chat_id text NOT NULL,
    name text NOT NULL,
    role text NOT NULL,
    agent_type text NOT NULL,
    messages jsonb NOT NULL,
    done integer NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, name)
);
ALTER TABLE teammates ADD COLUMN IF NOT EXISTS hired timestamptz NOT NULL DEFAULT now();

CREATE TABLE IF NOT EXISTS jobs (
    id bigserial PRIMARY KEY,
    chat_id text NOT NULL,
    tasks jsonb NOT NULL,
    status jsonb NOT NULL,
    results jsonb NOT NULL,
    done boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS web_pages (
    url text PRIMARY KEY,
    final_url text NOT NULL,
    status integer NOT NULL,
    text text NOT NULL,
    fetched timestamptz NOT NULL,
    used timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS image_descriptions (
    hash text PRIMARY KEY,
    description text NOT NULL,
    used timestamptz NOT NULL
);

-- No foreign key to chats: deleting a chat keeps the memories it produced.
CREATE TABLE IF NOT EXISTS memories (
    id bigserial PRIMARY KEY,
    scope text NOT NULL,  -- 'user', or 'workspace:' and the workspace folder's path
    category text NOT NULL CHECK (category IN ('semantic', 'episodic', 'procedural')),
    text text NOT NULL,
    embedding vector NOT NULL,  -- no fixed size, so a new embedding model can re-embed in place
    embed_model text NOT NULL,
    importance real NOT NULL CHECK (importance BETWEEN 0 AND 1),
    source_chat text,  -- null for memories added by hand
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    last_accessed timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS memories_scope ON memories (scope);

-- No foreign key to memories: the log outlives the memory it describes.
CREATE TABLE IF NOT EXISTS memory_events (
    id bigserial PRIMARY KEY,
    memory_id bigint,  -- null when no memory was made (NOOP, WITHHELD)
    scope text NOT NULL,
    op text NOT NULL CHECK (op IN ('ADD', 'UPDATE', 'DELETE', 'NOOP', 'EXPIRE', 'WITHHELD')),
    old_text text,
    new_text text,  -- for WITHHELD only the kind of secret, never the secret
    actor text NOT NULL CHECK (actor IN ('extractor', 'user', 'forgetting')),
    source_chat text,
    at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS memory_events_at ON memory_events (at);
