import { useEffect, useState } from "react";
import { ErrorNotice, Loading } from "./LoadState";
import { errorText } from "./api";
import DocumentChunks from "./DocumentChunks";
import { fileType } from "./documents";
import { ago } from "./IndexCard";

type IndexedFile = {
  path: string; // relative to the workspace
  kind: string;
  chunks: number;
  flagged: number;
  indexed_at: string;
};

// Every file the search index holds, workspace files and attached ones alike.
export default function IndexedFiles({ open }: { open: boolean }) {
  const [files, setFiles] = useState<IndexedFile[] | null>(null);
  const [problem, setProblem] = useState("");
  const [shown, setShown] = useState(""); // the path whose chunks are open

  useEffect(() => {
    if (open) load();
  }, [open]);

  function load() {
    setProblem("");
    fetch("/index/files")
      .then(async (response) => {
        if (!response.ok) throw new Error((await response.json()).detail);
        setFiles(await response.json());
      })
      .catch((error) => setProblem(errorText(error)));
  }

  return (
    <section className="settings-section">
      <h3>Indexed files {files && files.length > 0 && <span className="settings-source">{files.length}</span>}</h3>
      <p className="settings-help">Everything search can find, from the whole workspace.</p>
      {problem && <ErrorNotice message={problem} onRetry={load} />}
      {!files && !problem && <Loading />}
      {files?.length === 0 && <p className="settings-help">Nothing is indexed yet.</p>}
      {files && files.length > 0 && (
        <ul className="document-list">
          {files.map((file) => (
            <li key={file.path}>
              <div className="document-row">
                <span className={`document-type ${fileType(file.path).toLowerCase()}`}>{fileType(file.path)}</span>
                <div className="document-info">
                  <div className="document-name index-file-path">{file.path}</div>
                  <div className="settings-help">
                    {file.chunks === 1 ? "1 chunk" : `${file.chunks} chunks`}
                    {file.flagged > 0 && ` · ${file.flagged} flagged`} · indexed {ago(file.indexed_at)}
                  </div>
                </div>
                <button
                  type="button"
                  className="ghost"
                  onClick={() => setShown(shown === file.path ? "" : file.path)}
                  aria-expanded={shown === file.path}
                >
                  {shown === file.path ? "Hide chunks" : "Chunks"}
                </button>
              </div>
              {shown === file.path && <DocumentChunks path={file.path} />}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
