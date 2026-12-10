/**
 * An answer's data citations (DG-02.03), as the `final` event and thread history carry them:
 * the server keeps only data replies a data tool returned in the run, and fills every field
 * from the gateway's reply, none from the model. This checks their shape. `sql` and term names
 * can hold text from a question or the data: they are shown as text only, never as HTML.
 */

export interface DataTerm {
  id: string;
  name: string;
  kind: "metric" | "dimension" | "entity";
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
  row_count: number;
  truncated: boolean;
}

export interface DataGrounding {
  dataCitations: DataCitation[];
  /** How many numbers in the answer no cited result holds (DG-02.04); null when not checked. */
  numbersUnmatched: number | null;
}

const KINDS = new Set(["metric", "dimension", "entity"]);
const TRUST = new Set(["certified", "exploratory"]);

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
  return {
    query_id: str(item, "query_id"),
    source_id: str(item, "source_id"),
    sql: str(item, "sql"),
    tables: strings(item, "tables"),
    terms: terms.map(parseTerm),
    trust: trust as DataCitation["trust"],
    verified_query,
    executed_as: str(item, "executed_as"),
    row_count: count(item["row_count"]),
    truncated,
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
