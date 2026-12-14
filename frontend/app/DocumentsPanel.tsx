import { useEffect, useState } from "react";
import { deleteJson, errorText } from "./api";
import ConfirmDialog from "./ConfirmDialog";

type AttachedDocument = {
  name: string;
  path: string; // relative to the workspace
  size: number;
  added: string;
  chunks: number;
};

type IndexStatus = {
  state: string; // "not started", "indexing", "waiting" or "ready"
  done: number;
  total: number;
  problem: string;
  skipped: Record<string, string>; // path: why it couldn't be read
  last_lag: number | null; // seconds from an outside edit to its indexing
};

type Props = {
  open: boolean;
  onClose: () => void;
};

export default function DocumentsPanel({ open, onClose }: Props) {
  const [documents, setDocuments] = useState<AttachedDocument[] | null>(null); // null = loading
  const [notice, setNotice] = useState("");
  const [toDelete, setToDelete] = useState<AttachedDocument | null>(null);
  const [status, setStatus] = useState<IndexStatus | null>(null);

  useEffect(() => {
    if (open) load();
  }, [open]);

  async function load() {
    setNotice("");
    try {
      const response = await fetch("/documents");
      if (!response.ok) throw new Error((await response.json()).detail);
      setDocuments(await response.json());
      const statusResponse = await fetch("/index/status");
      if (statusResponse.ok) setStatus(await statusResponse.json());
    } catch (error) {
      setNotice(errorText(error));
    }
  }

  async function remove() {
    if (!toDelete) return;
    const name = toDelete.name;
    setToDelete(null);
    try {
      await deleteJson(`/documents/${encodeURIComponent(name)}`);
      await load();
    } catch (error) {
      setNotice(errorText(error));
    }
  }

  return (
    <>
      <div className={`inspect-backdrop ${open ? "open" : ""}`} onClick={onClose} />

      {/* Always rendered so it can slide out. */}
      <aside className={`inspect-panel settings-panel ${open ? "open" : ""}`}>
        <div className="inspect-header">
          <h2>Documents</h2>
          <button type="button" className="ghost" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>
        <div className="settings-body">
          <p className="settings-help">Attached documents are saved in the workspace&apos;s documents/ folder.</p>
          {status && <p className="settings-help">{statusText(status)}</p>}
          {status?.last_lag != null && (
            <p className="settings-help">Last outside change indexed {status.last_lag} s after it was saved.</p>
          )}
          {status?.problem && <p className="settings-warning">{status.problem}</p>}
          {notice && <p className="settings-warning">{notice}</p>}
          {documents?.length === 0 && <p className="settings-help">No documents yet. Attach one with the paperclip.</p>}
          {documents && documents.length > 0 && (
            <ul className="document-list">
              {documents.map((document) => (
                <li key={document.name} className="document-row">
                  <div>
                    <div className="document-name">{document.name}</div>
                    <div className="settings-help">
                      {sizeText(document.size)} · {chunksText(document.chunks)} · added{" "}
                      {new Date(document.added).toLocaleString()}
                    </div>
                  </div>
                  <button type="button" className="ghost" onClick={() => setToDelete(document)} aria-label={`Delete ${document.name}`}>
                    Delete
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </aside>

      <ConfirmDialog
        open={toDelete !== null}
        title="Delete document?"
        message={`"${toDelete?.name}" will be deleted from documents/ and from search. This can't be undone.`}
        confirmLabel="Delete"
        danger
        onConfirm={remove}
        onCancel={() => setToDelete(null)}
      />
    </>
  );
}

function sizeText(bytes: number) {
  if (bytes >= 1_000_000) return `${(bytes / 1_000_000).toFixed(1)} MB`;
  if (bytes >= 1000) return `${Math.round(bytes / 1000)} KB`;
  return `${bytes} bytes`;
}

function statusText(status: IndexStatus) {
  const skipped = Object.keys(status.skipped).length;
  const unread = skipped ? ` · ${skipped} couldn't be read` : "";
  if (status.state === "ready") return `Search index ready: ${status.total} workspace files${unread}.`;
  if (status.state === "not started") return "Search index is off.";
  return `Indexing workspace files: ${status.done} of ${status.total}${unread}…`;
}

function chunksText(chunks: number) {
  if (chunks === 0) return "not indexed yet";
  return chunks === 1 ? "1 chunk" : `${chunks} chunks`;
}
