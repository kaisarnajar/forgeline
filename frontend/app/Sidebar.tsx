import { CSSProperties, KeyboardEvent, PointerEvent, useEffect, useState } from "react";
import Icon from "./Icon";
import { ChatSummary } from "./types";

const WIDTH_KEY = "forgeline.sidebarWidth";
const DEFAULT_WIDTH = 260;
const MIN_WIDTH = 200;
const MAX_WIDTH = 420;

function clampWidth(width: number) {
  return Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(width)));
}

type Props = {
  open: boolean; // as a drawer, on narrow screens
  onClose: () => void;
  chats: ChatSummary[];
  activeId: string;
  disabled: boolean; // while a reply runs: no switching chats
  onNew: () => void;
  onOpen: (id: string) => void;
  onPin: (chat: ChatSummary) => void;
  onDelete: (chat: ChatSummary) => void;
};

const DAY_MS = 24 * 60 * 60 * 1000;

// "Today", "Yesterday", "Previous 7 days" or "Earlier", counted in whole calendar days.
function dateGroup(updated: string, now: Date) {
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const time = new Date(updated).getTime();
  if (time >= startOfToday) return "Today";
  if (time >= startOfToday - DAY_MS) return "Yesterday";
  if (time >= startOfToday - 7 * DAY_MS) return "Previous 7 days";
  return "Earlier";
}

export default function Sidebar({ open, onClose, chats, activeId, disabled, onNew, onOpen, onPin, onDelete }: Props) {
  const [query, setQuery] = useState("");
  const [width, setWidth] = useState(DEFAULT_WIDTH);

  // Read after the first render, so the server's HTML and the browser's first render match.
  useEffect(() => {
    const saved = Number(localStorage.getItem(WIDTH_KEY));
    if (saved) setWidth(clampWidth(saved));
  }, []);

  function changeWidth(next: number) {
    const clamped = clampWidth(next);
    setWidth(clamped);
    localStorage.setItem(WIDTH_KEY, String(clamped));
  }

  function startDrag(event: PointerEvent<HTMLDivElement>) {
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function drag(event: PointerEvent<HTMLDivElement>) {
    if (event.currentTarget.hasPointerCapture(event.pointerId)) changeWidth(event.clientX);
  }

  function resizeWithKeys(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "ArrowLeft") changeWidth(width - 20);
    if (event.key === "ArrowRight") changeWidth(width + 20);
  }

  const shown = chats.filter((chat) => chat.title.toLowerCase().includes(query.trim().toLowerCase()));
  const pinned = shown.filter((chat) => chat.pinned);
  const groups = new Map<string, ChatSummary[]>();
  const now = new Date();
  for (const chat of shown.filter((chat) => !chat.pinned)) {
    const group = dateGroup(chat.updated, now);
    groups.set(group, [...(groups.get(group) ?? []), chat]);
  }
  const list = (rows: ChatSummary[]) => (
    <ul className="chat-list">
      {rows.map((chat) => (
        <ChatRow
          key={chat.id}
          chat={chat}
          active={chat.id === activeId}
          disabled={disabled}
          onOpen={onOpen}
          onPin={onPin}
          onDelete={onDelete}
        />
      ))}
    </ul>
  );

  return (
    <>
      {open && <div className="sidebar-backdrop" onClick={onClose} />}
      <aside
        className={`sidebar${open ? " open" : ""}`}
        style={{ "--sidebar-width": `${width}px` } as CSSProperties} // the dragged width can't be a class
      >
        <button type="button" className="sidebar-new" onClick={onNew} disabled={disabled}>
          + New chat
        </button>
        {chats.length > 0 && (
          <input
            type="search"
            className="sidebar-search"
            placeholder="Search chats"
            aria-label="Search chats"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        )}
        {pinned.length > 0 && (
          <>
            <h2>Pinned</h2>
            {list(pinned)}
          </>
        )}
        {[...groups].map(([group, inGroup]) => (
          <div key={group}>
            <h2>{group}</h2>
            {list(inGroup)}
          </div>
        ))}
        {chats.length === 0 && <p className="sidebar-empty">Your chats will show up here.</p>}
        {chats.length > 0 && shown.length === 0 && <p className="sidebar-empty">No chat titles match.</p>}
      </aside>
      <div
        className="sidebar-resizer"
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize sidebar"
        aria-valuenow={width}
        aria-valuemin={MIN_WIDTH}
        aria-valuemax={MAX_WIDTH}
        tabIndex={0}
        title="Drag to resize · double-click to reset"
        onPointerDown={startDrag}
        onPointerMove={drag}
        onDoubleClick={() => changeWidth(DEFAULT_WIDTH)}
        onKeyDown={resizeWithKeys}
      />
    </>
  );
}

type RowProps = Omit<Props, "open" | "onClose" | "chats" | "activeId" | "onNew"> & { chat: ChatSummary; active: boolean };

function ChatRow({ chat, active, disabled, onOpen, onPin, onDelete }: RowProps) {
  return (
    <li className={active ? "active" : ""}>
      <button
        type="button"
        className="chat-open"
        onClick={() => onOpen(chat.id)}
        disabled={disabled}
        title={chat.title}
        aria-current={active ? "page" : undefined}
      >
        {chat.title}
      </button>
      <button
        type="button"
        className={`chat-action${chat.pinned ? " pinned" : ""}`}
        onClick={() => onPin(chat)}
        disabled={disabled}
        aria-label={`${chat.pinned ? "Unpin" : "Pin"} "${chat.title}"`}
        title={chat.pinned ? "Unpin chat" : "Pin chat"}
      >
        <Icon name="pin" size={15} />
      </button>
      <button
        type="button"
        className="chat-action chat-delete"
        onClick={() => onDelete(chat)}
        disabled={disabled}
        aria-label={`Delete "${chat.title}"`}
        title="Delete chat"
      >
        <Icon name="trash" size={15} />
      </button>
    </li>
  );
}
