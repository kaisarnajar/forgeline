import { ChatSummary } from "./types";

type Props = {
  chats: ChatSummary[];
  activeId: string;
  disabled: boolean; // while a reply runs: no switching chats
  onNew: () => void;
  onOpen: (id: string) => void;
  onPin: (chat: ChatSummary) => void;
  onDelete: (chat: ChatSummary) => void;
  onDeleteAll: () => void;
};

export default function Sidebar({ chats, activeId, disabled, onNew, onOpen, onPin, onDelete, onDeleteAll }: Props) {
  const pinned = chats.filter((chat) => chat.pinned);
  const others = chats.filter((chat) => !chat.pinned);
  const list = (shown: ChatSummary[]) => (
    <ul className="chat-list">
      {shown.map((chat) => (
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
    <aside className="sidebar">
      <button type="button" className="sidebar-new" onClick={onNew} disabled={disabled}>
        + New chat
      </button>
      {pinned.length > 0 && (
        <>
          <h2>Pinned</h2>
          {list(pinned)}
        </>
      )}
      <h2>Chats</h2>
      {others.length > 0 ? (
        list(others)
      ) : (
        <p className="sidebar-empty">
          {chats.length === 0 ? "Your chats will show up here." : "Every chat is pinned."}
        </p>
      )}
      {chats.length > 0 && (
        <button type="button" className="sidebar-delete-all" onClick={onDeleteAll} disabled={disabled}>
          Delete all chats
        </button>
      )}
    </aside>
  );
}

type RowProps = Omit<Props, "chats" | "activeId" | "onNew" | "onDeleteAll"> & { chat: ChatSummary; active: boolean };

function ChatRow({ chat, active, disabled, onOpen, onPin, onDelete }: RowProps) {
  return (
    <li className={active ? "active" : ""}>
      <button type="button" className="chat-open" onClick={() => onOpen(chat.id)} disabled={disabled} title={chat.title}>
        {chat.title}
      </button>
      <button
        type="button"
        className={`chat-action${chat.pinned ? " pinned" : ""}`}
        onClick={() => onPin(chat)}
        aria-label={`${chat.pinned ? "Unpin" : "Pin"} "${chat.title}"`}
        title={chat.pinned ? "Unpin chat" : "Pin chat"}
      >
        <Icon path="M9 4h6l-1 6 3 3H7l3-3-1-6M12 13v7" />
      </button>
      <button
        type="button"
        className="chat-action chat-delete"
        onClick={() => onDelete(chat)}
        disabled={disabled}
        aria-label={`Delete "${chat.title}"`}
        title="Delete chat"
      >
        <Icon path="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" />
      </button>
    </li>
  );
}

function Icon({ path }: { path: string }) {
  return (
    <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
      <path d={path} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
