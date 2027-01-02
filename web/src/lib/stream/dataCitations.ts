/**
 * An answer's data citations (DG-02.03), as the `final` event and thread history carry them:
 * the server keeps only data replies a data tool returned in the run, and fills every field
 * from the gateway's reply, none from the model. This checks their shape. `sql` and term names
 * can hold text from a question or the data: they are shown as text only, never as HTML.
 * `chart` is the one field the model chose (ADR 0019): it is checked again here, and a chart
 * that fails is dropped, not the citation.
 */
import { parseChart, type FlintChart } from "./flintChart";

export interface DataTerm {
  id: string;
  name: string;
  kind: "metric" | "dimension" | "entity";
}

export type DataCell = string | number | boolean | null;

export interface DataColumn {
  name: string;
  type: "string" | "number" | "boolean" | "date" | "timestamp" | "null";
  masked: boolean;
}

/** The rows a citation stands for (ADR 0018), copied by the server from the gateway's reply or,
 * for an uploaded table, from `query_table`'s: at most 50 rows, one cell per column. Cells and
 * column names are database or file text. */
export interface DataResult {
  columns: DataColumn[];
  rows: DataCell[][];
  truncated: boolean;
}

export interface DataCitation {
  query_id: string;
  source_id: string;
  sql: string;
  tables: string[];
  terms: DataTerm[];
  trust: "certified" | "exploratory";
  verified_query: boolean;
  executed_as: string;
  /** The person may not see every row of the tables read, so a total may be partial. */
  row_limited: boolean;
  /** The records have no date for the period asked for, so they are not limited to it. */
  undated: boolean;
  row_count: number;
  truncated: boolean;
  /** Null when the server sent none: a reply with no rows, or an older server. */
  result: DataResult | null;
  /** The model's Flint chart for `result`; null when there is none or it fails the checks. */
  chart: FlintChart | null;
}

export interface DataGrounding {
  dataCitations: DataCitation[];
  /** How many numbers in the answer no cited result holds (DG-02.04); null when not checked. */
  numbersUnmatched: number | null;
}

const KINDS = new Set(["metric", "dimension", "entity"]);
const TRUST = new Set(["certified", "exploratory"]);
const COLUMN_TYPES = new Set(["string", "number", "boolean", "date", "timestamp", "null"]);
const MAX_ROWS = 50; // the gateway's bound, which the server re-checks

function parseColumn(value: unknown): DataColumn {
  const item = record(value);
  const { type, masked } = item;
  if (typeof type !== "string" || !COLUMN_TYPES.has(type) || typeof masked !== "boolean") shape();
  return { name: str(item, "name"), type: type as DataColumn["type"], masked };
}

function cell(value: unknown): DataCell {
  return value === null || ["string", "number", "boolean"].includes(typeof value)
    ? (value as DataCell)
    : shape();
}

export function parseResult(value: unknown): DataResult | null {
  if (value === null || value === undefined) return null;
  const item = record(value);
  const { columns, rows, truncated } = item;
  if (!Array.isArray(columns) || !Array.isArray(rows) || typeof truncated !== "boolean") shape();
  if (rows.length > MAX_ROWS) shape();
  const parsed = columns.map(parseColumn);
  return {
    columns: parsed,
    rows: rows.map((row: unknown) =>
      Array.isArray(row) && row.length === parsed.length ? row.map(cell) : shape(),
    ),
    truncated,
  };
}

function shape(): never {
  throw new TypeError("shape");
}

function record(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : shape();
}

function str(item: Record<string, unknown>, key: string): string {
  const value = item[key];
  return typeof value === "string" ? value : shape();
}

function strings(item: Record<string, unknown>, key: string): string[] {
  const value = item[key];
  return Array.isArray(value) && value.every((entry) => typeof entry === "string")
    ? value
    : shape();
}

function count(value: unknown): number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : shape();
}

function parseTerm(value: unknown): DataTerm {
  const item = record(value);
  const kind = str(item, "kind");
  if (!KINDS.has(kind)) shape();
  return { id: str(item, "id"), name: str(item, "name"), kind: kind as DataTerm["kind"] };
}

function parseDataCitation(value: unknown): DataCitation {
  const item = record(value);
  const { terms, trust, verified_query, truncated } = item;
  if (
    !Array.isArray(terms) ||
    typeof trust !== "string" ||
    !TRUST.has(trust) ||
    typeof verified_query !== "boolean" ||
    typeof truncated !== "boolean"
  ) {
    return shape();
  }
  const result = parseResult(item["result"]);
  return {
    query_id: str(item, "query_id"),
    source_id: str(item, "source_id"),
    sql: str(item, "sql"),
    tables: strings(item, "tables"),
    terms: terms.map(parseTerm),
    trust: trust as DataCitation["trust"],
    verified_query,
    executed_as: str(item, "executed_as"),
    row_limited: item["row_limited"] === true,
    undated: item["undated"] === true,
    row_count: count(item["row_count"]),
    truncated,
    result,
    chart: parseChart(item["chart"], result),
  };
}

/** The data citation fields of a `final` payload or history message (schema version 1). */
export function parseDataGrounding(source: Record<string, unknown>): DataGrounding {
  const { data_citations: cited, numbers_unmatched: unmatched } = source;
  if (cited !== null && cited !== undefined && !Array.isArray(cited)) shape();
  return {
    dataCitations: (cited ?? []).map(parseDataCitation),
    numbersUnmatched: unmatched === null || unmatched === undefined ? null : count(unmatched),
  };
}
