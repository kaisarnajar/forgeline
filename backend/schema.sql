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
