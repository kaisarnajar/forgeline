import { ChatSummary } from "./types";

type Props = {
  chats: ChatSummary[];
  activeId: string;
  disabled: boolean; // while a reply runs: no switching chats
  onNew: () => void;
  onOpen: (id: string) => void;
  onDelete: (chat: ChatSummary) => void;
};

// The left sidebar: New chat, then the saved chats (newest first), each with a delete button.
export default function Sidebar({ chats, activeId, disabled, onNew, onOpen, onDelete }: Props) {
  return (
    <aside className="sidebar">
      <button type="button" className="sidebar-new" onClick={onNew} disabled={disabled}>
        + New chat
      </button>
      <h2>Chats</h2>
      {chats.length === 0 ? (
        <p className="sidebar-empty">Your chats will show up here.</p>
      ) : (
        <ul className="chat-list">
          {chats.map((chat) => (
            <li key={chat.id} className={chat.id === activeId ? "active" : ""}>
              <button
                type="button"
                className="chat-open"
                onClick={() => onOpen(chat.id)}
                disabled={disabled}
                title={chat.title}
              >
                {chat.title}
              </button>
              <button
                type="button"
                className="chat-delete"
                onClick={() => onDelete(chat)}
                disabled={disabled}
                aria-label={`Delete "${chat.title}"`}
                title="Delete chat"
              >
                <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
                  <path
                    d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </button>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}
