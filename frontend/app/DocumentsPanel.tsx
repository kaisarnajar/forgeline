import { useEffect, useState } from "react";
import { deleteJson, errorText } from "./api";
import ConfirmDialog from "./ConfirmDialog";
import DocumentChunks from "./DocumentChunks";
import IndexCard from "./IndexCard";
import IndexLog from "./IndexLog";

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
  skipped: Record<string, string>; // path: why it couldn't be read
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
  const [shown, setShown] = useState(""); // the document whose chunks are open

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
          <IndexCard open={open} />
          {status && <p className="settings-help">{statusText(status)}</p>}
          {notice && <p className="settings-warning">{notice}</p>}
          <IndexLog open={open} />
          <section className="settings-section">
            <h3>
              Attached documents {documents && documents.length > 0 && <span className="settings-source">{documents.length}</span>}
            </h3>
            <p className="settings-help">Saved in the workspace&apos;s documents/ folder, and searched with everything else.</p>
            {documents?.length === 0 && <p className="settings-help">No documents yet. Attach one with the paperclip.</p>}
            {documents && documents.length > 0 && (
              <ul className="document-list">
                {documents.map((document) => (
                  <li key={document.name}>
                    <div className="document-row">
                      <span className={`document-type ${fileType(document.name).toLowerCase()}`}>{fileType(document.name)}</span>
                      <div className="document-info">
                        <div className="document-name">{document.name}</div>
                        <div className="settings-help">
                          {sizeText(document.size)} · {chunksText(document.chunks)} · added{" "}
                          {new Date(document.added).toLocaleString()}
                        </div>
                      </div>
                      {document.chunks > 0 && (
                        <button
                          type="button"
                          className="ghost"
                          onClick={() => setShown(shown === document.name ? "" : document.name)}
                          aria-expanded={shown === document.name}
                        >
                          {shown === document.name ? "Hide chunks" : "Chunks"}
                        </button>
                      )}
                      <button type="button" className="ghost" onClick={() => setToDelete(document)} aria-label={`Delete ${document.name}`}>
                        Delete
                      </button>
                    </div>
                    {shown === document.name && <DocumentChunks name={document.name} />}
                  </li>
                ))}
              </ul>
            )}
          </section>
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

function fileType(name: string) {
  const dot = name.lastIndexOf(".");
  return dot === -1 ? "FILE" : name.slice(dot + 1).toUpperCase();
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
