import { call, type DataDeps } from "@/features/data/api";
import { count, list, record, str } from "@/features/data/parse";
import { SAFE_ID } from "@/lib/stream";

/**
 * The workspace's own databases (ADR 0024). Table and column names come from a customer's
 * database: untrusted text. No reply holds a password.
 */

export type Show = "listed" | "shown" | "counted" | "hidden";
export type SourceState = "draft" | "on" | "off";

export interface Place {
  host: string;
  port: number;
  dbname: string;
  username: string;
  ca_pem?: string;
}

export interface ChosenColumn {
  type: string;
  show: Show;
}

/** Table name to column name to choice. */
export type Chosen = Record<string, Record<string, ChosenColumn>>;

/** What only those who manage the source get. */
export interface SourceDetails {
  version: number;
  place: Place;
  tables: Chosen;
}

/** What a word means to the workspace; every member may read it. */
export interface Definition {
  name: string;
  text: string;
}

export interface DataSource {
  source_id: string;
  title: string;
  state: SourceState;
  details: SourceDetails | null;
  /** Whoever typed its password has left, or manages it no more. */
  change_password: boolean;
  definitions: Definition[];
  /** Whether the operator lets questions use definitions. */
  definitions_on: boolean;
}

export interface ListedColumn {
  type: string;
  /** It can hold any text, so it starts hidden. */
  text: boolean;
}

export interface SourceTables {
  tables: Record<string, Record<string, ListedColumn>>;
  /** Names of tables and columns that cannot be used. */
  unusable: string[];
  truncated: boolean;
  /** Whether the operator lets a column's values be shared with the AI provider. */
  value_lists: boolean;
}

/** A name from the database is a key here; `fromEntries` also keeps one such as `__proto__`. */
function mapped<T>(value: unknown, read: (item: unknown) => T): Record<string, T> {
  return Object.fromEntries(Object.entries(record(value)).map(([key, item]) => [key, read(item)]));
}

function bool(source: Record<string, unknown>, key: string): boolean {
  const value = source[key];
  if (typeof value !== "boolean") throw new TypeError("shape");
  return value;
}

function id(source: Record<string, unknown>): string {
  const value = str(source, "source_id");
  // It becomes a URL path segment.
  if (!SAFE_ID.test(value)) throw new TypeError("unsafe source id");
  return value;
}

function parseState(value: string): SourceState {
  if (value === "draft" || value === "on" || value === "off") return value;
  throw new TypeError("unknown state");
}

function parseShow(value: string): Show {
  if (value === "listed" || value === "shown" || value === "counted" || value === "hidden") {
    return value;
  }
  throw new TypeError("unknown choice");
}

function parseDetails(value: unknown): SourceDetails {
  const found = record(value);
  const place = record(found.place);
  return {
    version: count(found, "version"),
    place: {
      host: str(place, "host"),
      port: count(place, "port"),
      dbname: str(place, "dbname"),
      username: str(place, "username"),
      ...(typeof place.ca_pem === "string" ? { ca_pem: place.ca_pem } : {}),
    },
    tables: mapped(found.tables, (columns) =>
      mapped(columns, (item) => {
        const column = record(item);
        return { type: str(column, "type"), show: parseShow(str(column, "show")) };
      }),
    ),
  };
}

export function parseSources(body: unknown): DataSource[] {
  const all = record(body);
  return list(all, "sources").map((item) => {
    const found = record(item);
    const { details } = found;
    return {
      source_id: id(found),
      title: str(found, "title"),
      state: parseState(str(found, "state")),
      details: details === null || details === undefined ? null : parseDetails(details),
      change_password: found.change_password === true,
      // An API from before they existed sends none.
      definitions: (found.definitions === undefined ? [] : list(found, "definitions")).map(
        (one) => ({ name: str(record(one), "name"), text: str(record(one), "text") }),
      ),
      definitions_on: all.definitions_on === true,
    };
  });
}

function parseTables(body: unknown): SourceTables {
  const found = record(body);
  return {
    tables: mapped(found.tables, (columns) =>
      mapped(columns, (item) => {
        const column = record(item);
        return { type: str(column, "type"), text: bool(column, "text") };
      }),
    ),
    unusable: list(found, "unusable").map((item) => str(record(item), "name")),
    truncated: bool(found, "truncated"),
    value_lists: found.value_lists === true,
  };
}

const SOURCES = "/v1/workspace/data-sources";
const source = (sourceId: string) => `${SOURCES}/${encodeURIComponent(sourceId)}`;
const parseVersion = (body: unknown): number => count(record(body), "version");

export function listSources(deps: DataDeps): Promise<DataSource[]> {
  return call(deps, { path: SOURCES, method: "GET", parse: parseSources });
}

/** Whether the caller may connect and change them here. */
export function mayManage(deps: DataDeps): Promise<boolean> {
  return call(deps, {
    path: SOURCES,
    method: "GET",
    parse: (body) => record(body).can_manage === true,
  });
}

/** Tests the login, and saves the source as a draft if it works. */
export function connectSource(
  deps: DataDeps,
  body: { title: string; place: Place; password: string },
): Promise<{ sourceId: string; version: number }> {
  return call(deps, {
    path: SOURCES,
    method: "POST",
    body,
    parse: (reply) => ({ sourceId: id(record(reply)), version: parseVersion(reply) }),
  });
}

/** What is left out stays as it is. */
export function editSource(
  deps: DataDeps,
  sourceId: string,
  body: { version: number; title?: string; place?: Place; password?: string },
): Promise<number> {
  return call(deps, { path: source(sourceId), method: "PATCH", body, parse: parseVersion });
}

/** The tables and columns the login can read. */
export function listTables(deps: DataDeps, sourceId: string): Promise<SourceTables> {
  return call(deps, { path: `${source(sourceId)}/tables`, method: "GET", parse: parseTables });
}

export function saveTables(
  deps: DataDeps,
  sourceId: string,
  version: number,
  tables: Chosen,
  /** The person agreed that the AI provider gets all values of the `listed` columns. */
  shareValues: boolean,
): Promise<number> {
  return call(deps, {
    path: `${source(sourceId)}/tables`,
    method: "PUT",
    body: { version, tables, share_values: shareValues },
    parse: parseVersion,
  });
}

/** Replaces all of them. */
export function saveDefinitions(
  deps: DataDeps,
  sourceId: string,
  version: number,
  definitions: Definition[],
): Promise<number> {
  return call(deps, {
    path: `${source(sourceId)}/definitions`,
    method: "PUT",
    body: { version, definitions },
    parse: parseVersion,
  });
}

export function switchSource(
  deps: DataDeps,
  sourceId: string,
  version: number,
  on: boolean,
): Promise<number> {
  return call(deps, {
    path: `${source(sourceId)}/state`,
    method: "PUT",
    body: { version, on },
    parse: parseVersion,
  });
}

export function deleteSource(deps: DataDeps, sourceId: string): Promise<undefined> {
  return call(deps, { path: source(sourceId), method: "DELETE" });
}
