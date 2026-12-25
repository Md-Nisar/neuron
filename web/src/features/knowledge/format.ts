import type { KnowledgeDocument } from "./parse";

/** A byte count as people read it: B, KB, MB or GB, in thousands, as the limits are set. */
export function formatSize(bytes: number): string {
  if (bytes < 1e3) return `${String(bytes)} B`;
  if (bytes < 1e6) return `${(bytes / 1e3).toFixed(0)} KB`;
  if (bytes < 1e9) return `${(bytes / 1e6).toFixed(1)} MB`;
  return `${(bytes / 1e9).toFixed(1)} GB`;
}

const DAY = 86_400_000;

/** A timestamp as a short date ("12 Nov 2026"), or "Today" / "Yesterday"; "" if unreadable. */
export function formatDate(iso: string, now: Date = new Date()): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return "";
  const days = Math.floor(
    (Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) -
      Date.UTC(when.getFullYear(), when.getMonth(), when.getDate())) /
      DAY,
  );
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return when.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** The local date and time, to the minute. */
export function formatDateTime(iso: string): string {
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return "";
  return when.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

const KINDS: [RegExp, string][] = [
  [/\.pdf$/i, "PDF"],
  [/\.docx$/i, "Word"],
  [/\.xlsx$/i, "Excel"],
  [/\.pptx$/i, "PowerPoint"],
  [/\.csv$/i, "CSV"],
  [/\.(md|markdown)$/i, "Markdown"],
  [/\.txt$/i, "Text"],
];

/** What kind of document it is, for its row: a web page, else from its file name. */
export function documentKind(doc: Pick<KnowledgeDocument, "title" | "source_url">): string {
  if (doc.source_url !== null) return "Web page";
  return KINDS.find(([pattern]) => pattern.test(doc.title))?.[1] ?? "File";
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${String(n)} ${n === 1 ? one : many}`;
}

/**
 * A safe name to save a document under. Titles are untrusted (a file name or a fetched page's
 * title): control and format characters (bidi overrides, zero-width) and path or reserved
 * characters become `_`, as the server's `Content-Disposition` fallback does for ASCII.
 */
export function downloadName(title: string): string {
  const safe = title.replace(/[\p{C}\\/:*?"<>|]/gu, "_").slice(0, 150);
  const trimmed = trimSpacesAndDots(safe);
  return trimmed === "" ? "download" : trimmed;
}

/** `text` without leading or trailing whitespace and dots (a scan, so no regex backtracking). */
function trimSpacesAndDots(text: string): string {
  const edge = /[\s.]/;
  let start = 0;
  let end = text.length;
  while (start < end && edge.test(text[start] ?? "")) start++;
  while (end > start && edge.test(text[end - 1] ?? "")) end--;
  return text.slice(start, end);
}
