# DuckDB dux: a local "drag in a file and ask" app (preview)

Note, 2026-12-17, from DuckDB's announcement only ([blog][dux]); no code was read or run. The
follow-up ideas are in #830, deferred.

## What it is

- **dux** is an open-source desktop app for macOS and Windows ([code][repo]), written mostly in
  Swift. It is a preview, and no license is named in the post.
- **Conversational mode.** Drag in a CSV, Parquet or DuckDB file and ask questions. A local
  model writes DuckDB SQL, inspects files, summarises them and plots results with its own
  Vega-Lite renderer.
  - The model "is able to interact with DuckDB (and DuckDB only)".
  - "Your data never leaves your device."
- **Models.** Qwen 3.5 (35B-A3B, 27B, 9B and 4B) run through llama.cpp, on Metal or Vulkan.
  - The smallest is 2.7 GB and runs on 8 GB of RAM.
  - "Bigger models write better queries and cope better with messy questions".
- **Other tabs.** A SQL editor that runs as you type, the DuckDB command line, and QuickLook
  previews for Parquet, DuckDB and SQLite files.
- **Not stated.** No limits on the model's SQL are described, no semantic layer, and no
  accuracy measurement.

## Against Neuron

- **Uploads already answer questions.** RAG-11.01 (v1.4.0) gives the agent `find_tables` and
  `query_table` over uploaded CSV and XLSX tables. Each query runs on SQLite in memory, locked
  down by its authorizer, a time limit, a memory cap and row caps (ADR 0014, "tables").
  - ADR 0014 rejected DuckDB because of the extra dependencies, a checker that parses SQL
    differently from the engine it guards, and an Excel reader downloaded at run time.
- **The Data Gateway is not the home for uploads.**
  - It serves PostgreSQL sources an operator registers, under the caller's database role.
  - Uploads would need a new source type and a second SQL dialect in its validator.
  - Its certified metrics and verified queries assume a curated model, which an uploaded file
    does not have.
- **dux trusts its model; Neuron does not.** dux is one person's own files on one laptop, so
  it has no security design that Neuron could reuse. It does show that "drag in a file and ask"
  is the expected experience.

## Ideas worth evaluating (#830)

1. Queries across two uploaded tables in the same base. This needs an ADR 0014 amendment.
2. Parquet uploads, without a runtime extension download.
3. Charts of results in the web client, built by code from the returned rows.
4. Column statistics (min, max, distinct and null counts) in `find_tables`.
5. A small local model for private deployments, measured on the table eval cases.

[dux]: https://duckdb.org/2026/12/16/dux-preview.html
[repo]: https://github.com/duckdb/dux
