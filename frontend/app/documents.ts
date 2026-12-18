// What the attach button offers besides images; the backend checks the type and size again.
export const DOCUMENT_TYPES = [
  ".pdf", ".docx", ".md", ".markdown", ".txt", ".rst", ".html", ".htm", ".json", ".yaml", ".yml", ".toml",
  ".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".c", ".h", ".cpp", ".cs", ".rb", ".php", ".sh", ".sql", ".css",
].join(",");

// "PDF", "MD"...: the badge on a file's row.
export function fileType(path: string) {
  const name = path.slice(path.lastIndexOf("/") + 1);
  const dot = name.lastIndexOf(".");
  return dot <= 0 ? "FILE" : name.slice(dot + 1).toUpperCase(); // ".gitignore" has no extension
}

export type DocumentChip = { id: string; name: string; status: string; path?: string; pendingId?: string; failed?: boolean };

export function attachTitle(canSeeImages: boolean, canAttachDocuments: boolean) {
  if (canSeeImages && canAttachDocuments) return "Attach images or documents (or paste or drop them)";
  if (canAttachDocuments) return "Attach documents (PDF, Word, text, code). No model here can read images.";
  if (canSeeImages) return "Attach images (or paste or drop them)";
  return "No model here can read images, and Search documents is off in Settings";
}
