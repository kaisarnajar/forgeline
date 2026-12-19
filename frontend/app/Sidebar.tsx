import Icon from "./Icon";
import { ChatSummary } from "./types";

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
  onDeleteAll: () => void;
};

export default function Sidebar({ open, onClose, chats, activeId, disabled, onNew, onOpen, onPin, onDelete, onDeleteAll }: Props) {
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
    <>
      {open && <div className="sidebar-backdrop" onClick={onClose} />}
      <aside className={`sidebar${open ? " open" : ""}`}>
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
    </>
  );
}

type RowProps = Omit<Props, "open" | "onClose" | "chats" | "activeId" | "onNew" | "onDeleteAll"> & { chat: ChatSummary; active: boolean };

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
