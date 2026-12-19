import { useEffect, useState } from "react";
import { deleteJson, errorText, postJson } from "./api";
import ConfirmDialog from "./ConfirmDialog";
import StatTile from "./StatTile";
import Panel from "./Panel";
import { ErrorNotice, Loading } from "./LoadState";

type Memory = {
  id: number;
  scope: string; // "user" or "workspace:<path>"
  category: "semantic" | "episodic" | "procedural";
  text: string;
  importance: number;
  source_chat: string | null;
  created_at: string;
  last_accessed: string;
  flagged: boolean; // it gives orders, so recall never uses it
};

type MemoryEvent = {
  id: number;
  op: "ADD" | "UPDATE" | "DELETE" | "NOOP" | "EXPIRE" | "WITHHELD";
  old_text: string | null;
  new_text: string | null; // for WITHHELD, the kind of secret
  actor: "extractor" | "user" | "forgetting";
  source_chat: string | null;
  at: string;
};

type MemoryStats = {
  by_category: { semantic: number; episodic: number; procedural: number };
  by_scope: { user: number; workspace: number };
  writes_today: number;
  recall_ms: number | null; // null when no turn in the last 7 days recalled
  memories_per_answer: number | null;
  extract_ms: number | null;
  updates: number;
  deletes: number;
  your_edits: number;
  your_deletes: number;
};

const TOO_MANY_WRITES = 50; // a store growing this fast is saving things it shouldn't

type Props = {
  open: boolean;
  version: number; // goes up when a reply changed memory, so an open panel reloads
  chatIds: string[]; // saved chats, so "from chat" only shows for one that still exists
  canOpenChat: boolean;
  onOpenChat: (id: string) => void;
  onClose: () => void;
};

const GROUPS = [
  { category: "procedural", title: "Standing instructions" },
  { category: "semantic", title: "Facts" },
  { category: "episodic", title: "Events" },
] as const;

const KINDS = { semantic: "Fact", episodic: "Event", procedural: "Instruction" };

export default function MemoryPanel({ open, version, chatIds, canOpenChat, onOpenChat, onClose }: Props) {
  const [memories, setMemories] = useState<Memory[] | null>(null); // null = loading
  const [memoryOn, setMemoryOn] = useState(true);
  const [notice, setNotice] = useState("");
  const [draft, setDraft] = useState({ text: "", category: "semantic", scope: "user" });
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<{ id: number; text: string } | null>(null);
  const [rowError, setRowError] = useState<{ id: number; text: string } | null>(null);
  const [confirmAll, setConfirmAll] = useState(false);
  const [toDelete, setToDelete] = useState<Memory | null>(null);
  const [moving, setMoving] = useState<Memory | null>(null); // asking before moving it to agent.md
  const [moved, setMoved] = useState("");
  const [events, setEvents] = useState<MemoryEvent[] | null>(null);
  const [stats, setStats] = useState<MemoryStats | null>(null);

  useEffect(() => {
    if (!open) return;
    setNotice("");
    setMoved("");
    setEditing(null);
    setRowError(null);
    load();
    fetch("/settings")
      .then((response) => response.json())
      .then((data) => setMemoryOn(Boolean(data.settings.find((row: { key: string }) => row.key === "memory")?.value)))
      .catch(() => {});
  }, [open, version]);

  async function load() {
    setNotice("");
    try {
      const response = await fetch("/memories");
      if (!response.ok) throw new Error((await response.json()).detail);
      setMemories(await response.json());
      const eventsResponse = await fetch("/memory/events");
      if (!eventsResponse.ok) throw new Error((await eventsResponse.json()).detail);
      setEvents(await eventsResponse.json());
      const statsResponse = await fetch("/memory/stats");
      if (!statsResponse.ok) throw new Error((await statsResponse.json()).detail);
      setStats(await statsResponse.json());
    } catch (error) {
      setNotice(errorText(error));
    }
  }

  function chatLink(chatId: string | null) {
    if (!chatId || !chatIds.includes(chatId)) return null;
    return (
      <>
        {" · "}
        <button type="button" className="memory-link" disabled={!canOpenChat} onClick={() => onOpenChat(chatId)}>
          from chat
        </button>
      </>
    );
  }

  async function add() {
    setAdding(true);
    setNotice("");
    try {
      await postJson("/memories", draft);
      setDraft((prev) => ({ ...prev, text: "" }));
      await load();
    } catch (error) {
      setNotice(errorText(error));
    } finally {
      setAdding(false);
    }
  }

  function startEdit(next: { id: number; text: string } | null) {
    setEditing(next);
    setRowError(null);
  }

  async function saveEdit() {
    if (!editing) return;
    try {
      await postJson(`/memories/${editing.id}`, { text: editing.text }, "PUT");
      setEditing(null);
      setRowError(null);
      await load();
    } catch (error) {
      setRowError({ id: editing.id, text: errorText(error) });
    }
  }

  async function remove(id: number) {
    setToDelete(null);
    try {
      await deleteJson(`/memories/${id}`);
      await load();
    } catch (error) {
      setRowError({ id, text: errorText(error) });
    }
  }

  async function moveToAgentFile() {
    if (!moving) return;
    const memory = moving;
    setMoving(null);
    try {
      const data = await postJson(`/memories/${memory.id}/to-agent-md`, {});
      setMoved(data.added ? `Moved to ${data.file}: it now applies to every message.` : `Already in ${data.file}, so it was only removed from memory.`);
      await load();
    } catch (error) {
      setRowError({ id: memory.id, text: errorText(error) });
    }
  }

  async function removeAll() {
    setConfirmAll(false);
    try {
      await deleteJson("/memories");
      await load();
    } catch (error) {
      setNotice(errorText(error));
    }
  }

  return (
    <>
      <Panel open={open} title="Memory" onClose={onClose}>
        <div className="settings-body">
          {!memoryOn && <p className="settings-warning">Memory is off in Settings, so nothing new is remembered or recalled.</p>}

          {stats && <StatsBlock stats={stats} />}

          <section className="settings-section">
            <h3>Add a memory</h3>
            <div className="memory-add">
              <input
                type="text"
                value={draft.text}
                placeholder="For example: I write backends in Go"
                aria-label="New memory"
                onChange={(e) => setDraft((prev) => ({ ...prev, text: e.target.value }))}
                onKeyDown={(e) => e.key === "Enter" && draft.text.trim() && !adding && add()}
              />
              <select aria-label="Kind" value={draft.category} onChange={(e) => setDraft((prev) => ({ ...prev, category: e.target.value }))}>
                <option value="semantic">Fact</option>
                <option value="procedural">Instruction</option>
                <option value="episodic">Event</option>
              </select>
              <select aria-label="Whose" value={draft.scope} onChange={(e) => setDraft((prev) => ({ ...prev, scope: e.target.value }))}>
                <option value="user">You</option>
                <option value="workspace">This workspace</option>
              </select>
              <button type="button" onClick={add} disabled={!draft.text.trim() || adding}>
                {adding ? "Adding…" : "Add"}
              </button>
            </div>
            {notice && memories !== null && <p className="settings-error">{notice}</p>}
            {moved && <p className="settings-help">{moved}</p>}
          </section>

          {memories === null ? (
            notice ? <ErrorNotice message={notice} onRetry={load} /> : <Loading />
          ) : memories.length === 0 ? (
            <p className="settings-help">Nothing remembered yet.</p>
          ) : (
            GROUPS.map(({ category, title }) => {
              const group = memories.filter((memory) => memory.category === category);
              if (group.length === 0) return null;
              return (
                <section key={category} className="settings-section">
                  <h3>
                    {title} <span className="settings-source">{group.length}</span>
                  </h3>
                  {group.map((memory) => (
                    <div key={memory.id} className="memory-row">
                      {editing?.id === memory.id ? (
                        <div className="memory-edit">
                          <input
                            type="text"
                            value={editing.text}
                            aria-label="Memory text"
                            autoFocus
                            onChange={(e) => setEditing({ id: memory.id, text: e.target.value })}
                            onKeyDown={(e) => {
                              if (e.key === "Enter") saveEdit();
                              if (e.key === "Escape") {
                                e.preventDefault(); // cancel the edit, not the whole panel
                                startEdit(null);
                              }
                            }}
                          />
                          <button type="button" onClick={saveEdit} disabled={!editing.text.trim()}>
                            Save
                          </button>
                          <button type="button" className="ghost" onClick={() => startEdit(null)}>
                            Cancel
                          </button>
                        </div>
                      ) : (
                        <div className="memory-line">
                          <span className="memory-text">{memory.text}</span>
                          <span className="memory-scope">{memory.scope === "user" ? "you" : "workspace"}</span>
                          <span className="memory-actions">
                            <button
                              type="button"
                              className="ghost"
                              onClick={() => startEdit({ id: memory.id, text: memory.text })}
                              aria-label={`Edit "${memory.text}"`}
                            >
                              Edit
                            </button>
                            {memory.category === "procedural" && !memory.flagged && (
                              <button type="button" className="ghost" onClick={() => setMoving(memory)} aria-label={`Move "${memory.text}" to agent.md`}>
                                Move to agent.md
                              </button>
                            )}
                            <button type="button" className="ghost" onClick={() => setToDelete(memory)} aria-label={`Delete "${memory.text}"`}>
                              Delete
                            </button>
                          </span>
                        </div>
                      )}
                      <p className="settings-help">
                        {KINDS[memory.category]} · since {day(memory.created_at)} · last used {day(memory.last_accessed)}
                        {chatLink(memory.source_chat)}
                      </p>
                      {memory.flagged && (
                        <p className="settings-error">Never used: it tells Forgeline to send, fetch or run something. Edit or delete it.</p>
                      )}
                      {rowError?.id === memory.id && <p className="settings-error">{rowError.text}</p>}
                    </div>
                  ))}
                </section>
              );
            })
          )}

          {events && (
            <section className="settings-section">
              <details>
                <summary>
                  <h3>
                    Recent changes <span className="settings-source">{events.length}</span>
                  </h3>
                </summary>
                {events.length === 0 ? (
                  <p className="settings-help">No changes yet.</p>
                ) : (
                  events.map((event) => (
                    <div key={event.id} className="memory-row">
                      <div className="memory-event">
                        <span className={`memory-op ${event.op.toLowerCase()}`}>{event.op}</span>
                        <span className="memory-text">{describeEvent(event)}</span>
                      </div>
                      <p className="settings-help">
                        {when(event.at)} · by {actorName(event)}
                        {chatLink(event.source_chat)}
                      </p>
                    </div>
                  ))
                )}
              </details>
            </section>
          )}

          {memories && memories.length > 0 && (
            <div className="danger-zone">
              <p className="settings-help">Forget everything Forgeline remembers about you and this workspace.</p>
              <button type="button" className="ghost danger-ghost" onClick={() => setConfirmAll(true)}>
                Delete all memories
              </button>
            </div>
          )}
        </div>
      </Panel>

      <ConfirmDialog
        open={moving !== null}
        title="Move to agent.md?"
        message={`"${moving?.text}" will be added to ${moving?.scope === "user" ? "~/.forgeline/agent.md" : "workspace/agent.md"}, so it applies to every message, and removed from memory.`}
        confirmLabel="Move"
        onConfirm={moveToAgentFile}
        onCancel={() => setMoving(null)}
      />

      <ConfirmDialog
        open={toDelete !== null}
        title="Delete memory?"
        message={`"${toDelete?.text}" will be forgotten. This can't be undone.`}
        confirmLabel="Delete"
        danger
        onConfirm={() => toDelete && remove(toDelete.id)}
        onCancel={() => setToDelete(null)}
      />

      <ConfirmDialog
        open={confirmAll}
        title="Delete all memories?"
        message="Forget everything Forgeline remembers about you and this workspace. This can't be undone."
        confirmLabel="Delete all"
        danger
        onConfirm={removeAll}
        onCancel={() => setConfirmAll(false)}
      />
    </>
  );
}

function plural(count: number, word: string) {
  return `${count} ${count === 1 ? word : word + "s"}`;
}

function StatsBlock({ stats }: { stats: MemoryStats }) {
  const { semantic, episodic, procedural } = stats.by_category;
  const ms = (value: number | null) => (value === null ? "—" : value < 1000 ? `${Math.round(value)} ms` : `${(value / 1000).toFixed(1)} s`);
  return (
    <section className="settings-section memory-stats">
      <div className="stat-tiles">
        <StatTile value={semantic} label="Facts" />
        <StatTile value={episodic} label="Events" />
        <StatTile value={procedural} label="Instructions" />
        <StatTile value={stats.writes_today} label="Writes today" warn={stats.writes_today > TOO_MANY_WRITES} />
      </div>
      <p className="settings-help">
        Yours {stats.by_scope.user} · this workspace&apos;s {stats.by_scope.workspace}
        {stats.writes_today > TOO_MANY_WRITES && <span className="settings-error"> · unusually many writes today: check Recent changes</span>}
      </p>
      <h3>Last 7 days</h3>
      <dl title="Timings cover chats in every workspace">
        <dt>Recall</dt>
        <dd>
          {ms(stats.recall_ms)} avg
          {stats.memories_per_answer !== null && ` · ${stats.memories_per_answer.toFixed(1)} memories per answer`}
        </dd>
        <dt>Extraction</dt>
        <dd>{ms(stats.extract_ms)} avg</dd>
        <dt>Changes</dt>
        <dd>
          {plural(stats.updates, "update")} · {plural(stats.deletes, "delete")} by Forgeline
          <span className="settings-help"> (contradictions)</span>
        </dd>
        <dt>Your fixes</dt>
        <dd>
          {plural(stats.your_edits, "edit")} · {plural(stats.your_deletes, "delete")}
        </dd>
      </dl>
    </section>
  );
}

function describeEvent(event: MemoryEvent) {
  if (event.op === "UPDATE") return `"${event.old_text}" → "${event.new_text}"`;
  if (event.op === "DELETE" || event.op === "EXPIRE") return `"${event.old_text}"`;
  if (event.op === "NOOP") return `"${event.new_text}" (already known)`;
  if (event.op === "WITHHELD") return `a ${event.new_text} (not stored)`;
  return `"${event.new_text}"`;
}

function actorName(event: MemoryEvent) {
  if (event.actor === "user") return "you";
  if (event.actor === "extractor") return "Forgeline";
  return event.op === "EXPIRE" ? "forgetting (unused too long)" : "forgetting (memory full)";
}

function when(timestamp: string) {
  return new Date(timestamp).toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

function day(timestamp: string) {
  return new Date(timestamp).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}
