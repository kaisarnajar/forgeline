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

type Props = {
  open: boolean;
  onClose: () => void;
};

export default function DocumentsPanel({ open, onClose }: Props) {
  const [documents, setDocuments] = useState<AttachedDocument[] | null>(null); // null = loading
  const [notice, setNotice] = useState("");
  const [toDelete, setToDelete] = useState<AttachedDocument | null>(null);

  useEffect(() => {
    if (open) load();
  }, [open]);

  async function load() {
    setNotice("");
    try {
      const response = await fetch("/documents");
      if (!response.ok) throw new Error((await response.json()).detail);
      setDocuments(await response.json());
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
          {notice && <p className="settings-warning">{notice}</p>}
          {documents?.length === 0 && <p className="settings-help">No documents yet. Attach one with the paperclip.</p>}
          {documents && documents.length > 0 && (
            <ul className="document-list">
              {documents.map((document) => (
                <li key={document.name} className="document-row">
                  <div>
                    <div className="document-name">{document.name}</div>
                    <div className="settings-help">
                      {sizeText(document.size)} · {document.chunks ? `${document.chunks} chunks` : "not indexed yet"} · added{" "}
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
