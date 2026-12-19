import { useEffect, useState } from "react";
import { errorText, postJson } from "./api";
import ConfirmDialog from "./ConfirmDialog";
import Panel from "./Panel";
import { ErrorNotice, Loading } from "./LoadState";
import { scrollBehavior } from "./hooks";
import McpCards, { McpServer } from "./McpCards";
import { Theme, saveTheme, savedTheme } from "./theme";

type SettingRow = {
  key: string;
  label: string;
  help: string;
  kind: "text" | "secret" | "int" | "bool";
  section: string;
  minimum: number;
  source: "settings.json" | "environment" | "default";
  restart: boolean; // read once at startup
  pending_restart: boolean; // changed, but the running backend still uses the old value
  value: string | number | boolean; // an API key comes masked, like "sk-…a1b2"
};

type ConfigFile = { file: string; config: string; status: string; servers?: McpServer[] };

export type SettingsData = {
  settings: SettingRow[];
  models: string[];
  images?: boolean; // whether some model here can read images
  mcp: ConfigFile;
  hooks: ConfigFile;
  skills: { status: string };
  errors?: Record<string, string>;
};

type Props = {
  open: boolean;
  onClose: () => void;
  onSaved: (data: SettingsData) => void; // after settings change, so the page can follow (model, approval)
  chatCount: number;
  onDeleteAllChats: () => void; // asks first, in the page's own dialog
};

const SOURCES = { "settings.json": "saved here", environment: "from the environment", default: "default" };

export default function SettingsPanel({ open, onClose, onSaved, chatCount, onDeleteAllChats }: Props) {
  const [data, setData] = useState<SettingsData | null>(null);
  const [theme, setTheme] = useState<Theme>("system");
  const [draft, setDraft] = useState<Record<string, string | number | boolean>>({}); // edited, not saved yet
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState("");
  const [mcpText, setMcpText] = useState("");
  const [hooksText, setHooksText] = useState("");
  const [fileNotice, setFileNotice] = useState<{ mcp?: string; hooks?: string }>({});
  const [busy, setBusy] = useState(""); // what is being saved: "settings", "mcp", "reconnect" or "hooks"
  const [confirmDiscard, setConfirmDiscard] = useState(false);

  useEffect(() => {
    if (!open) return;
    setDraft({});
    setErrors({});
    setNotice("");
    setFileNotice({});
    setTheme(savedTheme());
    load();
  }, [open]);

  function load() {
    setNotice("");
    fetch("/settings")
      .then(async (response) => {
        if (!response.ok) throw new Error((await response.json()).detail);
        show(await response.json());
      })
      .catch((error) => setNotice(errorText(error)));
  }

  function show(next: SettingsData) {
    setData(next);
    setMcpText(next.mcp.config);
    setHooksText(next.hooks.config);
  }

  // What a field shows: the edit if there is one; a secret field starts empty (its value is masked).
  function shown(row: SettingRow) {
    if (row.key in draft) return draft[row.key];
    return row.kind === "secret" ? "" : row.value;
  }

  async function saveSettings() {
    setBusy("settings");
    setNotice("");
    try {
      const next: SettingsData = await postJson("/settings", { values: draft }, "PUT");
      show(next);
      setErrors(next.errors ?? {});
      if (Object.keys(next.errors ?? {}).length === 0) {
        setDraft({});
        setNotice("Saved.");
        onSaved(next);
      }
    } catch (error) {
      setNotice(errorText(error));
    } finally {
      setBusy("");
    }
  }

  async function saveFile(which: "mcp" | "hooks", reconnect = false) {
    setBusy(reconnect ? "reconnect" : which);
    setFileNotice((prev) => ({ ...prev, [which]: "" }));
    try {
      let next: SettingsData = await postJson(`/settings/${which}`, { config: which === "mcp" ? mcpText : hooksText }, "PUT");
      if (reconnect) next = await postJson("/mcp/reconnect", {});
      show(next);
      const done = which === "hooks" ? "Saved; hooks apply at once." : reconnect ? "Saved and reconnected." : "Saved. Reconnect to apply.";
      setFileNotice((prev) => ({ ...prev, [which]: done }));
    } catch (error) {
      setFileNotice((prev) => ({ ...prev, [which]: errorText(error) }));
    } finally {
      setBusy("");
    }
  }

  const sections = data ? [...new Set(data.settings.map((row) => row.section))] : [];
  const unsavedCount = Object.keys(draft).length;
  const changed = unsavedCount > 0;
  const unsaved = changed || (data !== null && (mcpText !== data.mcp.config || hooksText !== data.hooks.config));

  function requestClose() {
    if (unsaved) setConfirmDiscard(true);
    else onClose();
  }

  return (
    <>
      {/* Before the panel, so it closes first and the panel can return focus to the Settings button. */}
      <ConfirmDialog
        open={confirmDiscard}
        title="Discard changes?"
        message="Your unsaved changes in Settings will be lost."
        confirmLabel="Discard"
        danger
        onConfirm={() => {
          setConfirmDiscard(false);
          onClose();
        }}
        onCancel={() => setConfirmDiscard(false)}
      />

      <Panel open={open} title="Settings" onClose={requestClose}>
        {!data ? (
          <div className="settings-body">{notice ? <ErrorNotice message={notice} onRetry={load} /> : <Loading />}</div>
        ) : (
          <div className="settings-body">
            <nav className="settings-nav" aria-label="Settings sections">
              {["Appearance", ...sections, "MCP servers", "Hooks", "Data"].map((section) => (
                <button key={section} type="button" className="ghost" onClick={() => scrollToSection(section)}>
                  {section}
                </button>
              ))}
            </nav>
            <section id={sectionId("Appearance")} className="settings-section">
              <h3>Appearance</h3>
              <div className="settings-field">
                <label htmlFor="setting-theme">Theme</label>
                <select
                  id="setting-theme"
                  value={theme}
                  onChange={(e) => {
                    const next = e.target.value as Theme;
                    setTheme(next);
                    saveTheme(next);
                  }}
                >
                  <option value="system">System</option>
                  <option value="light">Light</option>
                  <option value="dark">Dark</option>
                </select>
                <p className="settings-help">Applies at once and is saved in this browser. System follows your computer.</p>
              </div>
            </section>
            {sections.map((section) => (
              <section key={section} id={sectionId(section)} className="settings-section">
                <h3>{section}</h3>
                {data.settings
                  .filter((row) => row.section === section)
                  .map((row) => (
                    <Field
                      key={row.key}
                      row={row}
                      value={shown(row)}
                      error={errors[row.key]}
                      models={["model", "side_model", "vision_model"].includes(row.key) ? data.models : []}
                      onChange={(value) => setDraft((prev) => ({ ...prev, [row.key]: value }))}
                    />
                  ))}
              </section>
            ))}

            {data.skills.status && <p className="settings-warning">{data.skills.status}</p>}
            <ConfigEditor
              title="MCP servers"
              file={data.mcp}
              text={mcpText}
              onText={setMcpText}
              notice={fileNotice.mcp}
              busy={busy}
              actions={[
                { label: busy === "mcp" ? "Saving..." : "Save", run: () => saveFile("mcp") },
                { label: busy === "reconnect" ? "Reconnecting..." : "Save & reconnect", run: () => saveFile("mcp", true) },
              ]}
            />
            <ConfigEditor
              title="Hooks"
              file={data.hooks}
              text={hooksText}
              onText={setHooksText}
              notice={fileNotice.hooks}
              busy={busy}
              actions={[{ label: busy === "hooks" ? "Saving..." : "Save", run: () => saveFile("hooks") }]}
            />
            <section id={sectionId("Data")} className="settings-section">
              <h3>Data</h3>
              <p className="settings-help">Delete every saved chat, pinned ones too. Memories stay unless you choose to forget them.</p>
              <div className="settings-actions">
                <button type="button" className="danger" onClick={onDeleteAllChats} disabled={chatCount === 0}>
                  Delete all chats{chatCount > 0 && ` (${chatCount})`}
                </button>
              </div>
            </section>
            {(changed || notice) && (
              <div className="settings-savebar">
                <span className="settings-notice">
                  {changed ? `${unsavedCount} unsaved ${unsavedCount === 1 ? "change" : "changes"}` : notice}
                </span>
                {changed && (
                  <button type="button" onClick={saveSettings} disabled={busy !== ""}>
                    {busy === "settings" ? "Saving..." : "Save settings"}
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </Panel>

    </>
  );
}

type FieldProps = {
  row: SettingRow;
  value: string | number | boolean;
  error?: string;
  models: string[];
  onChange: (value: string | number | boolean) => void;
};

function Field({ row, value, error, models, onChange }: FieldProps) {
  const id = `setting-${row.key}`;
  const input =
    row.kind === "bool" ? (
      <input id={id} type="checkbox" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />
    ) : (
      <input
        id={id}
        type={row.kind === "secret" ? "password" : row.kind === "int" ? "number" : "text"}
        min={row.kind === "int" ? row.minimum : undefined}
        value={String(value)}
        placeholder={row.kind === "secret" ? (String(row.value) || "Not set") + " (type to replace)" : undefined}
        list={models.length ? `${id}-options` : undefined}
        autoComplete="off"
        onChange={(e) => onChange(e.target.value)}
      />
    );
  return (
    <div className={`settings-field ${row.kind === "bool" ? "toggle" : ""}`}>
      <label htmlFor={id}>{row.label}</label>
      {input}
      {models.length > 0 && (
        <datalist id={`${id}-options`}>
          {models.map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>
      )}
      <p className="settings-help">
        {row.help} <span className="settings-source">({SOURCES[row.source]})</span>
        {row.restart && !row.pending_restart && <span className="settings-source"> · needs a restart</span>}
      </p>
      {row.pending_restart && <p className="settings-warning">Saved: restart the backend to apply it.</p>}
      {error && <p className="settings-error">{error}</p>}
    </div>
  );
}

type EditorProps = {
  title: string;
  file: ConfigFile;
  text: string;
  onText: (text: string) => void;
  notice?: string;
  busy: string;
  actions: { label: string; run: () => void }[];
};

function sectionId(section: string) {
  return `settings-${section.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
}

function scrollToSection(section: string) {
  document.getElementById(sectionId(section))?.scrollIntoView({ behavior: scrollBehavior(), block: "start" });
}

function ConfigEditor({ title, file, text, onText, notice, busy, actions }: EditorProps) {
  return (
    <section id={sectionId(title)} className="settings-section">
      <h3>
        {title} <span className="settings-source">{file.file}</span>
      </h3>
      {file.servers?.length ? <McpCards servers={file.servers} /> : <pre className="settings-status">{file.status}</pre>}
      <textarea
        className="settings-config"
        value={text}
        onChange={(e) => onText(e.target.value)}
        spellCheck={false}
        rows={10}
        placeholder="Empty: none. See the .example.json file for the format."
      />
      <div className="settings-actions">
        {actions.map((action) => (
          <button key={action.label} type="button" onClick={action.run} disabled={busy !== ""}>
            {action.label}
          </button>
        ))}
        {notice && <span className="settings-notice">{notice}</span>}
      </div>
    </section>
  );
}
