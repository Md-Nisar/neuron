# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Typed application settings."""

from __future__ import annotations

import ipaddress
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from cryptography.exceptions import UnsupportedAlgorithm
from psycopg.conninfo import conninfo_to_dict
from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from neuron_agent import __version__
from neuron_agent.errors.base import AuthorizationError, ValidationAppError
from neuron_agent.security.input_policy import validate_safe_url

_HTTPS = "https://"
# Every secret in the development Compose stacks and their SQL contains this (L-07).
_DEVELOPMENT_MARKER = "local-only"

Environment = Literal["development", "staging", "production", "test"]
CheckpointerBackend = Literal["auto", "memory", "postgres", "none"]
LimitsBackend = Literal["auto", "memory", "postgres"]
AuthMode = Literal["none", "jwt"]
# Knowledge Engine (ADR 0014 K3, K8). `nvidia` is always hosted; `openai_compatible` (TEI, vLLM,
# OpenAI) is whatever the operator declares; `fake` makes no network call.
EmbeddingProviderName = Literal["nvidia", "openai_compatible", "fake"]
ProcessingLocality = Literal["hosted", "self_hosted"]
ProcessingPolicy = Literal["allow_hosted", "self_hosted_only"]
# Browsers send origins as lowercase `scheme://host[:port]`; CORS matching is exact.
# Starlette compares hostnames without the port, so entries can't carry ports or schemes.
# Model identifier prefixes `create_chat_model` can build.
# `openai_compatible` is a self-hosted server (vLLM, SGLang) at APP_OPENAI_COMPATIBLE_BASE_URL.
SUPPORTED_PROVIDERS = frozenset({"openai", "nvidia", "anthropic", "openai_compatible"})
# Instance-metadata names; link-local addresses are refused by address.
_METADATA_HOSTS = frozenset({"metadata.google.internal", "metadata.azure.internal"})
# A host whose last label is numeric is an IPv4 address to URL parsers (WHATWG), in any form.
_NUMERIC_LABEL = re.compile(r"(0x[0-9a-f]*|[0-9]+)")
_HOST_PATTERN = re.compile(r"^(\*|(\*\.)?[a-z0-9.-]+)$")
_ORIGIN_PATTERN = re.compile(r"^https?://([a-z0-9.-]+|\[[0-9a-f:]+\])(:[0-9]{1,5})?$")


def _check_operator_base_url(prefix: str, url: str, *, env: str, has_key: bool) -> None:
    """Check an operator's `<prefix>_BASE_URL`: http(s) with a host and nothing else; https in
    production, and in staging when `<prefix>_API_KEY` is set. A private address is allowed:
    the operator, not a user, chooses it (ADR 0014, amendment "external sources")."""
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise ValueError(
            f"{prefix}_BASE_URL must be an http(s) URL with a host and "
            "no credentials, query or fragment"
        )
    if env == "production" and parts.scheme != "https":
        # Text goes to this server; never in clear text in production (L-10).
        raise ValueError(f"{prefix}_BASE_URL must use https in production")
    if env in {"staging", "production"} and parts.scheme != "https" and has_key:
        raise ValueError(
            f"{prefix}_BASE_URL must use https when {prefix}_API_KEY is set in staging/production"
        )


_SSLMODE_RANK = {
    "disable": 0,
    "allow": 1,
    "prefer": 2,
    "require": 3,
    "verify-ca": 4,
    "verify-full": 5,
}


def _is_loopback_bind(host: str) -> bool:
    """Whether a bind address is reachable from this machine only."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _is_metadata_host(hostname: str) -> bool:
    """A link-local address, a well-known cloud instance-metadata name, or an IPv4 address in a
    non-canonical form (integer, hex, octal or short), which HTTP clients may read as either."""
    name = hostname.lower().rstrip(".")
    if name in _METADATA_HOSTS:
        return True
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return bool(_NUMERIC_LABEL.fullmatch(name.rsplit(".", 1)[-1]))
    return address.is_link_local or address == ipaddress.ip_address("fd00:ec2::254")


def _is_internal_host(url: str) -> bool:
    """True unless `validate_safe_url` accepts the URL's literal host as public.

    Names are not resolved and redirects are not followed, so a public name that resolves to a
    private address passes (an accepted gap, see SECURITY.md). The scheme is checked by the
    callers, so `http` is classified like `https` here.
    """
    try:
        validate_safe_url(url, allow_http=True)
    except (AuthorizationError, ValidationAppError):
        return True
    return False


class Settings(BaseSettings):
    """Environment-backed application settings."""

    model_config = SettingsConfigDict(
        env_prefix="APP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # A validation error must never echo the raw input: it holds DSNs and keys.
        hide_input_in_errors=True,
    )

    name: str = "neuron-agent"
    version: str = __version__
    env: Environment = "development"
    # Loopback unless set; `neuron-api` refuses a public bind without an explicit APP_ENV.
    host: str = "127.0.0.1"
    # Render sets a bare PORT, which must beat the image's APP_PORT default, so it is first.
    port: int = Field(
        default=8000, ge=1, le=65_535, validation_alias=AliasChoices("PORT", "APP_PORT")
    )
    log_level: str = "INFO"
    default_model: str = "openai:gpt-5.4-mini"
    # Tried in order when the default model's call fails after its retries (ADR 0009). A JSON
    # list such as ["anthropic:<model>", "openai:<model>"]; empty means no fallback.
    fallback_models: list[str] = Field(default_factory=list, max_length=3)
    request_timeout_seconds: int = Field(default=60, ge=1, le=300)
    # MCP servers the operator exposes (ADR 0009): a JSON file, read at start-up.
    mcp_servers: Path | None = None
    # Bearer token per server name, a JSON object. Never the caller's token.
    mcp_bearer_tokens: dict[str, SecretStr] = Field(default_factory=dict)
    mcp_max_output_bytes: int = Field(default=16_384, ge=1024, le=262_144)
    # The identity provider's token endpoint and Neuron's confidential client there, for servers
    # with `"auth": "user"`: each call acts as the signed-in user (ADR 0022).
    mcp_token_exchange_url: str | None = None
    mcp_token_exchange_client_id: str | None = None
    mcp_token_exchange_client_secret: SecretStr | None = None
    # Per-user memory (ADR 0009): off unless enabled. The limits are per user.
    memory_enabled: bool = False
    memory_max_items: int = Field(default=50, ge=1, le=1000)
    memory_max_chars: int = Field(default=500, ge=20, le=2000)
    memory_ttl_days: int | None = Field(default=None, ge=1, le=3650)
    # Audit events also go to a hash-chained Postgres table (ADR 0021); needs the Postgres
    # checkpointer.
    audit_log_enabled: bool = False
    # Company workspaces beside each user's personal one (ADR 0023); needs the Postgres
    # checkpointer, JWT login and a least-privilege database role in every environment.
    workspaces_enabled: bool = False
    # What one company may use, beside each member's own limits; the stricter one refuses. Tokens
    # count over APP_USER_TOKEN_BUDGET_WINDOW_SECONDS.
    workspace_token_budget: int = Field(default=1_000_000, ge=1, le=1_000_000_000)
    workspace_max_concurrent_runs: int = Field(default=20, ge=1, le=10_000)
    # Stored bytes and documents in the company's knowledge bases, counted until purged.
    workspace_max_bytes: int = Field(default=10_000_000_000, ge=1_024, le=10**15)
    workspace_max_documents: int = Field(default=10_000, ge=1, le=10_000_000)
    tool_timeout_seconds: int = Field(default=20, ge=1, le=60)
    max_agent_iterations: int = Field(default=8, ge=1, le=25)
    provider_max_retries: int = Field(default=2, ge=0, le=5)
    # Model calls per minute this process may make, retries included; calls wait for a slot.
    # Unset means no limit. Set it a little under the provider's own rate limit.
    provider_max_requests_per_minute: int | None = Field(default=None, ge=1, le=100_000)
    max_output_tokens: int = Field(default=4000, ge=1, le=16_384)
    max_prompt_chars: int = Field(default=12_000, ge=100, le=200_000)
    max_request_body_bytes: int = Field(default=65_536, ge=1024, le=1_048_576)
    rate_limit_enabled: bool = True
    rate_limit_requests_per_window: int = Field(default=60, ge=1, le=10_000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3600)
    rate_limit_burst: int = Field(default=20, ge=1, le=10_000)
    trusted_proxies: list[str] = Field(default_factory=list)
    # Cloudflare's published edge ranges. CF-Connecting-IP is read only from these peers:
    # every other proxy forwards a client-supplied value unchanged. Empty ignores the header.
    cloudflare_proxies: list[str] = Field(default_factory=list)
    enable_langsmith: bool = False
    # Outside development, LangSmith traces carry no prompts or answers unless this is true.
    langsmith_content_approved: bool = False
    # Production only: names the record (ticket, ADR, review) that approved content capture.
    langsmith_content_approval_record: str | None = Field(default=None, max_length=200)
    otel_enabled: bool = False
    # None uses APP_NAME.
    otel_service_name: str | None = None
    # Head sampling for new traces; an incoming `traceparent` keeps its sampled flag.
    otel_traces_sample_ratio: float = Field(default=1.0, ge=0.0, le=1.0)
    otel_export_timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    # Read under the standard OpenTelemetry names; the exporter appends /v1/traces etc.
    otel_exporter_otlp_endpoint: str = Field(
        default="http://localhost:4318",
        pattern=r"^https?://",
        validation_alias=AliasChoices(
            "APP_OTEL_EXPORTER_OTLP_ENDPOINT",
            "OTEL_EXPORTER_OTLP_ENDPOINT",
        ),
    )
    # `key=value` pairs, comma-separated and URL-encoded, such as an auth header.
    otel_exporter_otlp_headers: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "APP_OTEL_EXPORTER_OTLP_HEADERS",
            "OTEL_EXPORTER_OTLP_HEADERS",
        ),
    )
    # Not used by this code: read only so the transport check below sees every header the
    # exporters merge in from the environment themselves.
    otel_exporter_otlp_traces_headers: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "APP_OTEL_EXPORTER_OTLP_TRACES_HEADERS",
            "OTEL_EXPORTER_OTLP_TRACES_HEADERS",
        ),
    )
    otel_exporter_otlp_metrics_headers: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "APP_OTEL_EXPORTER_OTLP_METRICS_HEADERS",
            "OTEL_EXPORTER_OTLP_METRICS_HEADERS",
        ),
    )
    # Knowledge Engine (ADR 0014; RAG-01.01). Off until v1.1.0 is released; on, it needs the
    # Postgres checkpointer and a database with the pgvector extension.
    knowledge_enabled: bool = False
    # Token roles a base may be shared with (RAG-09.03). Empty, the default: no sharing by role.
    # List group roles only, never one every user holds: any base admin may grant a listed role,
    # and a base shared with it is searched for all of its holders.
    knowledge_sharing_roles: list[str] = Field(default_factory=list)
    # Knowledge Engine embeddings (ADR 0014 K3, K8; RAG-02.03). The default profile is the spike's
    # (RAG-00.02): NVIDIA's API catalog, for development only, at 1,024 dimensions.
    knowledge_embedding_provider: EmbeddingProviderName = "nvidia"
    knowledge_embedding_model: str = Field(
        default="nvidia/nemotron-3.5-embed-1b", min_length=1, max_length=200
    )
    # pgvector indexes `halfvec` with HNSW up to 4,000 dimensions.
    knowledge_embedding_dimensions: int = Field(default=1024, ge=1, le=4000)
    # Required for `openai_compatible`, the server's `/v1` base URL; `nvidia` ignores it.
    knowledge_embedding_base_url: str | None = None
    # `openai_compatible` only; `nvidia` uses NVIDIA_API_KEY.
    knowledge_embedding_api_key: SecretStr | None = None
    # Where `openai_compatible` processes text. Unset means hosted, which fails closed below.
    knowledge_embedding_locality: ProcessingLocality = "hosted"
    # Texts per embedding request. Unset means 1 for `nvidia` and 32 otherwise (see the property).
    knowledge_embedding_batch_size: int | None = Field(default=None, ge=1, le=256)
    knowledge_embedding_timeout_seconds: int = Field(default=30, ge=1, le=300)
    knowledge_embedding_max_retries: int = Field(default=3, ge=0, le=8)
    # Embedding requests one job keeps in flight. 1 suits a rate-limited tier (NVIDIA's free one);
    # raise it where the provider's limit allows, for faster ingestion and re-index.
    knowledge_embedding_concurrency: int = Field(default=1, ge=1, le=16)
    # The model a re-index builds a new index profile with (RAG-09.04, ADR 0014 amendment):
    # set on the API and the worker for the whole re-index, then moved into the settings above.
    # Batch size, timeout and retries are shared with the active model.
    knowledge_reindex_embedding_provider: EmbeddingProviderName | None = None
    knowledge_reindex_embedding_model: str | None = Field(
        default=None, min_length=1, max_length=200
    )
    knowledge_reindex_embedding_dimensions: int | None = Field(default=None, ge=1, le=4000)
    knowledge_reindex_embedding_base_url: str | None = None
    knowledge_reindex_embedding_api_key: SecretStr | None = None
    knowledge_reindex_embedding_locality: ProcessingLocality = "hosted"
    # `self_hosted_only` forbids hosted embedding for every knowledge base.
    knowledge_processing_policy: ProcessingPolicy = "allow_hosted"
    # Original uploaded files (ADR 0014; RAG-01.03). `local` is a directory, normally a volume;
    # staging/production need APP_KNOWLEDGE_BLOB_LOCAL_ALLOWED=true for it (one node, a volume).
    # Parsing caps (RAG-02.02): bytes per file, pages, and extracted characters per page.
    knowledge_parse_max_bytes: int = Field(default=50_000_000, ge=1_024, le=200_000_000)
    knowledge_parse_max_pages: int = Field(default=2_000, ge=1, le=10_000)
    knowledge_parse_max_page_chars: int = Field(default=50_000, ge=1_000, le=200_000)
    # Chunk size in estimated tokens (RAG-02.04): 400 is about the spike's 1,200 characters.
    knowledge_chunk_max_tokens: int = Field(default=400, ge=50, le=8_000)
    # Cells stored for `query_table` per document (RAG-11.01); tables past it stay text only.
    knowledge_table_max_cells: int = Field(default=200_000, ge=0, le=1_000_000)
    # `query_table` queries running at once in a process (RAG-11.01): SQLite's 256 MB heap cap
    # is shared by the whole process, so each extra query narrows the others' share.
    knowledge_table_query_concurrency: int = Field(default=2, ge=1, le=8)
    # Search (RAG-04.01). Dense candidates come from an exact scan while the readable bases hold
    # at most this many embeddings, else from HNSW; the spike's measured default (RAG-00.02).
    knowledge_exact_scan_max_chunks: int = Field(default=10_000, ge=0, le=10_000_000)
    # Dense candidates below this cosine similarity are dropped; with no full-text match either,
    # the search is `no_relevant_results`.
    knowledge_search_min_similarity: float = Field(default=0.0, ge=-1.0, le=1.0)
    knowledge_search_mode: Literal["hybrid", "dense", "fts"] = "hybrid"
    # Reranking of the fused candidates (RAG-09.01). Unset means `nvidia` when the embeddings are
    # NVIDIA's and NVIDIA_API_KEY is set (the eval's gain, docs/releases/v1.2.0-rerank-eval.md),
    # else `none`. The reranker is hosted: the policy and each base's setting apply as for
    # embeddings. A timeout or error keeps the RRF order.
    knowledge_reranker: Literal["none", "nvidia"] | None = None
    knowledge_reranker_model: str = Field(
        default="nvidia/nemotron-3.5-rerank-8b",
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*$",
    )
    # The 8B reranker took 3.8 s at p95 over 40 candidates (#620): 3 s would cut off more
    # than one search in 20.
    knowledge_reranker_timeout_seconds: float = Field(default=6.0, ge=0.5, le=30.0)
    # Knowledge bases one user may have (RAG-03.01; ADR 0014 requirement 7). Tombstoned ones
    # do not count.
    knowledge_max_bases_per_user: int = Field(default=20, ge=1, le=1_000)
    # Uploads one API process reads at once (RAG-03.02): each holds about twice
    # APP_KNOWLEDGE_PARSE_MAX_BYTES in memory (the body as read, then a copy) while its type is
    # checked. More are `429`.
    knowledge_upload_concurrency: int = Field(default=4, ge=1, le=64)
    # Downloads one API process sends at once: each holds the whole file in memory. More are
    # `429`. Uploads and downloads also cap one owner at two slots each.
    knowledge_download_concurrency: int = Field(default=4, ge=1, le=64)
    # What one user may hold (RAG-02.05; ADR 0014 requirement 7), checked before an upload is
    # stored. Stored bytes, documents and parsed pages count every document until it is purged;
    # documents being ingested (queued, parsing, embedding) count while their base is live.
    knowledge_max_bytes_per_user: int = Field(default=1_000_000_000, ge=1_024, le=10**13)
    knowledge_max_documents_per_user: int = Field(default=1_000, ge=1, le=100_000)
    knowledge_max_pages_per_user: int = Field(default=20_000, ge=1, le=10_000_000)
    knowledge_max_ingesting_per_user: int = Field(default=5, ge=1, le=1_000)
    # docling-serve for PDF and Office files (RAG-02.02): its base URL, reachable only from the
    # worker; a total deadline per file; and a cap on its JSON reply.
    # No credentials in the URL: docling-serve is reached only over the internal network.
    knowledge_parser_url: str | None = Field(default=None, pattern=r"^https?://[^@/?#]+(/[^@]*)?$")
    knowledge_parser_timeout_seconds: int = Field(default=900, ge=10, le=7_200)
    knowledge_parser_max_response_bytes: int = Field(
        default=64_000_000, ge=1_000_000, le=512_000_000
    )
    # OCR for PDFs (RAG-14.06): `if_needed` parses without it, about twice as fast, and parses
    # again with it when over a tenth of the pages have no text (a scan); `always` OCRs every PDF,
    # which also reads text inside figures.
    knowledge_parser_ocr: Literal["if_needed", "always"] = "if_needed"
    knowledge_blob_backend: Literal["local", "s3"] = "local"
    knowledge_blob_root: str = Field(default="var/knowledge-blobs", min_length=1)
    knowledge_blob_local_allowed: bool = False
    # `s3`: a private bucket. The endpoint is for S3-compatible servers; unset means AWS. Unset
    # credentials fall back to the standard AWS chain (environment, web identity, instance role).
    knowledge_blob_bucket: str | None = Field(
        default=None, pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$"
    )
    knowledge_blob_endpoint: str | None = None
    knowledge_blob_region: str | None = None
    knowledge_blob_access_key_id: SecretStr | None = None
    knowledge_blob_secret_access_key: SecretStr | None = None
    # "auto" resolves to memory in development/test; staging/production must choose explicitly.
    checkpointer: CheckpointerBackend = "auto"
    checkpointer_setup_on_startup: bool = False
    # Development/test fake model only (ADR 0012 decision 4); 0 and None keep the instant answer.
    fake_model_ttft_ms: int = Field(default=0, ge=0, le=10_000)
    fake_model_tokens_per_second: int = Field(default=0, ge=0, le=1_000)
    fake_model_output_tokens: int | None = Field(default=None, ge=1, le=2_000)
    # Where the rate limit, token budget and run guards live. "auto" resolves to memory in
    # development/test; staging/production must choose explicitly (production: postgres).
    limits_backend: LimitsBackend = "auto"
    postgres_dsn: SecretStr | None = None
    # Direct, non-pooled DSN of the migrator role; read only by `persistence.cli` (ADR 0008).
    postgres_migration_dsn: SecretStr | None = None
    # The runtime role `setup` grants DML to (ADR 0008 decision 15); a plain role name.
    postgres_app_role: str = Field(default="neuron_app", pattern=r"^[a-z_][a-z0-9_]{0,62}$")
    # The ingestion worker's role (ADR 0014; RAG-01.02): with knowledge on, `setup` grants it the
    # knowledge-table rights it needs, when it exists.
    postgres_worker_role: str = Field(default="neuron_worker", pattern=r"^[a-z_][a-z0-9_]{0,62}$")
    # `neuron-worker` (RAG-02.01): its own DSN, as the worker role; read only by the worker.
    postgres_worker_dsn: SecretStr | None = None
    worker_concurrency: int = Field(default=2, ge=1, le=32)
    # SIGTERM waits this long for running jobs, then releases them to be retried.
    worker_drain_seconds: float = Field(default=30.0, ge=0, le=600)
    # A job whose worker sent no heartbeat for this long is retried by another worker's sweep.
    worker_stalled_seconds: float = Field(default=30.0, ge=3, le=3600)
    # A document left in a non-terminal status, or a tombstone left unpurged, with no live job
    # for this long is queued again by the reconcile task (RAG-07.02).
    worker_reconcile_after_seconds: float = Field(default=3600.0, ge=60, le=604_800)
    # A stored file no document names is deleted once it is this old (RAG-07.02). At least an
    # hour, well past an upload's 300 s body deadline, so an upload in flight keeps its file.
    worker_orphan_blob_grace_seconds: float = Field(default=86_400.0, ge=3600, le=2_592_000)
    # Touched while the worker is healthy; the container health check reads its age. In the
    # user's home, not a world-writable directory.
    worker_health_file: str = Field(
        default_factory=lambda: str(Path.home() / ".neuron-worker.health"), min_length=1
    )
    postgres_pool_max_size: int = Field(default=10, ge=1, le=100)
    postgres_pool_timeout_seconds: int = Field(default=10, ge=1, le=120)
    max_history_tokens: int = Field(default=8000, ge=256, le=200_000)
    max_thread_messages: int = Field(default=200, ge=2, le=10_000)
    stream_heartbeat_seconds: int = Field(default=15, ge=1, le=120)
    run_timeout_seconds: int = Field(default=120, ge=1, le=900)
    shutdown_drain_seconds: float = Field(default=5.0, ge=0, le=60)
    max_concurrent_streams: int = Field(default=100, ge=1, le=10_000)
    max_concurrent_runs_per_user: int = Field(default=2, ge=1, le=1000)
    user_token_budget: int = Field(default=100_000, ge=1, le=10_000_000)
    user_token_budget_window_seconds: int = Field(default=3600, ge=1, le=86_400)
    thread_retention_days: int = Field(default=30, ge=1, le=3650)
    user_data_export_max_bytes: int = Field(default=5_000_000, ge=65_536, le=50_000_000)
    auth_mode: AuthMode = "none"
    # Development only (staging and production refuse APP_AUTH_MODE=none): lets `neuron-api`
    # serve without authentication on a non-loopback APP_HOST, such as 0.0.0.0 in a container
    # whose port is published on loopback only. Anyone who can reach the port has full access.
    allow_unauthenticated_public_bind: bool = False
    auth_issuer: str | None = None
    auth_issuer_id: str = Field(
        default="default", min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$"
    )
    auth_audit_success_enabled: bool = False
    auth_audience: str | None = None
    auth_jwks_url: str | None = None
    auth_algorithms: list[str] = Field(default_factory=lambda: ["RS256", "ES256"])
    auth_leeway_seconds: int = Field(default=30, ge=0, le=300)
    auth_jwks_cache_seconds: int = Field(default=300, ge=1, le=86_400)
    auth_jwks_timeout_seconds: int = Field(default=5, ge=1, le=30)
    auth_token_max_bytes: int = Field(default=16_384, ge=1024, le=131_072)
    auth_require_typ: bool = False
    auth_scope_claim: str = "scope"
    auth_roles_claim: str | None = "roles"
    # The token claim with the caller's own record id, such as an employee ID, for the Data
    # Gateway ("my leave balance"). Unset: the gateway does not know which record is theirs.
    # Map it from a directory field that people cannot edit themselves.
    auth_employee_id_claim: str | None = None
    auth_role_permissions: dict[str, list[str]] = Field(default_factory=dict)
    identity_hash_key: SecretStr | None = None
    # The Data Gateway identity assertion (ADR 0016 decision 2): an EC P-256 private key in PEM,
    # the issuer the gateway expects (Neuron's public URL) and, during a rotation, the previous
    # public keys still published in the JWKS. Unset means no assertion can be minted.
    identity_assertion_key: SecretStr | None = None
    identity_assertion_issuer: str | None = None
    identity_assertion_previous_public_keys: list[str] = Field(default_factory=list, max_length=3)
    # The Data Gateway's tools (DG-01.12): unset means no data tool is registered. The service
    # token is the one the gateway checks (`APP_DATA_GATEWAY_SERVICE_TOKEN` on both sides); the
    # gateway is the only private address the API calls, and only through its own client.
    data_gateway_url: str | None = None
    data_gateway_service_token: SecretStr | None = None
    # Above the gateway's own engine budget (with engine `t4`, Auto Ontology's timeout plus the
    # triage call), and within the run's: a call cut short is "unavailable" to the user while the
    # gateway still answers and audits it.
    data_gateway_timeout_seconds: float = Field(default=60.0, gt=0, le=900)
    # Make a caller with no knowledge base look up the connected databases before answering.
    data_gateway_list_first: bool = True
    # Count the rows of a data reply that lists them, and give the model the counts (#1020).
    data_gateway_count_rows: bool = True
    # Only for `prune`, which finishes a company's deletion (ADR 0024 decision 11): its own EC P-256
    # private key in PEM. The gateway accepts it for deleting that company's sources only.
    data_gateway_deletion_key: SecretStr | None = None
    # Each company's or person's own database, set up in the web app (ADR 0024).
    workspace_data_sources_enabled: bool = False
    # Charts the model chooses with Flint (ADR 0019): `self` is Neuron's own sidecar at
    # APP_FLINT_URL; `hosted` is Microsoft's endpoint, which receives each cited result's rows,
    # so it is refused in staging/production; `off` (the default) keeps ADR 0018's rule chart.
    flint_endpoint: Literal["self", "hosted", "off"] = "off"
    flint_url: str | None = None
    flint_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    cors_allowed_origins: list[str] = Field(default_factory=list)
    # None resolves to exposed in development/test and hidden in staging/production.
    expose_api_docs: bool | None = None
    # Empty disables the Host check; `/health/*` is always exempt for platform probes.
    allowed_hosts: list[str] = Field(default_factory=list)
    # 0 disables HSTS; set it only when every client reaches the API over TLS.
    hsts_max_age_seconds: int = Field(default=0, ge=0, le=63_072_000)
    openai_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "APP_OPENAI_API_KEY",
            "OPENAI_API_KEY",
        ),
    )

    nvidia_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "APP_NVIDIA_API_KEY",
            "NVIDIA_API_KEY",
        ),
    )

    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "APP_ANTHROPIC_API_KEY",
            "ANTHROPIC_API_KEY",
        ),
    )

    # `openai_compatible` chat models (RAG-10.05): the server's `/v1` base URL, set by the
    # operator like the embedding base URL. The key is optional (a keyless private server).
    openai_compatible_base_url: str | None = None
    openai_compatible_api_key: SecretStr | None = None

    # Only the name LangSmith itself reads: an `APP_`-prefixed copy would pass validation
    # here and still leave the client without a key.
    langsmith_api_key: SecretStr | None = Field(default=None, validation_alias="LANGSMITH_API_KEY")
    # libpq's own password variable, which the Compose stacks set; read here only to refuse a
    # committed development value (L-07).
    pgpassword: SecretStr | None = Field(default=None, validation_alias="PGPASSWORD")

    @field_validator("postgres_app_role", "postgres_worker_role")
    @classmethod
    def reject_reserved_role_names(cls, value: str) -> str:
        """`pg_` names are reserved for Postgres' predefined roles."""
        if value.startswith("pg_"):
            raise ValueError("postgres role names must not start with pg_")
        return value

    @field_validator(
        "openai_api_key",
        "nvidia_api_key",
        "anthropic_api_key",
        "langsmith_api_key",
        "knowledge_embedding_api_key",
        "knowledge_embedding_base_url",
        "knowledge_reindex_embedding_api_key",
        "knowledge_reindex_embedding_base_url",
        "knowledge_parser_url",
        "openai_compatible_base_url",
        "openai_compatible_api_key",
        mode="before",
    )
    @classmethod
    def empty_provider_key_is_unset(cls, value: object) -> object:
        """`OPENAI_API_KEY=` (as copied from `.env.example`) means no key, not an empty one."""
        return None if value == "" else value

    @field_validator(
        "knowledge_blob_bucket",
        "knowledge_blob_endpoint",
        "knowledge_blob_region",
        "knowledge_blob_access_key_id",
        "knowledge_blob_secret_access_key",
        mode="before",
    )
    @classmethod
    def blank_blob_setting_is_unset(cls, value: object) -> object:
        """A blank or whitespace-only blob setting means unset, so the checks below see it."""
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    def provider_api_key(self, provider: str) -> SecretStr | None:
        """Return the API key for a `default_model` provider prefix, if one is configured."""
        key = {
            "openai": self.openai_api_key,
            "nvidia": self.nvidia_api_key,
            "anthropic": self.anthropic_api_key,
            "openai_compatible": self.openai_compatible_api_key,
        }.get(provider)
        return key if key is not None and key.get_secret_value() else None

    @model_validator(mode="after")
    def validate_fallback_models(self) -> Settings:
        """Refuse a fallback that could not be built, repeats a model, or is never reached.

        A model that hangs is retried until every attempt times out before the fallback is
        tried; if that takes the whole run, the fallback never answers.
        """
        attempts_seconds = self.request_timeout_seconds * (self.provider_max_retries + 1)
        if self.fallback_models and attempts_seconds >= self.run_timeout_seconds:
            raise ValueError(
                "APP_FALLBACK_MODELS is never reached when the default model hangs: "
                "APP_REQUEST_TIMEOUT_SECONDS x (APP_PROVIDER_MAX_RETRIES + 1) "
                f"= {attempts_seconds}s must be under APP_RUN_TIMEOUT_SECONDS "
                f"({self.run_timeout_seconds}s)"
            )
        seen = {self.default_model}
        for identifier in self.fallback_models:
            provider, separator, name = identifier.partition(":")
            if provider not in SUPPORTED_PROVIDERS or not separator or not name:
                raise ValueError(
                    "APP_FALLBACK_MODELS entries must be provider:model with provider one of "
                    + ", ".join(sorted(SUPPORTED_PROVIDERS))
                )
            if identifier in seen:
                raise ValueError("APP_FALLBACK_MODELS must not repeat a model")
            seen.add(identifier)
        return self

    @model_validator(mode="after")
    def require_provider_key_outside_tests(self) -> Settings:
        """Fail early for live model execution in production-like environments."""
        if self.env not in {"staging", "production"}:
            return self
        for identifier in (self.default_model, *self.fallback_models):
            provider = identifier.partition(":")[0]
            if provider == "openai_compatible":
                continue  # A self-hosted server may need no key; its base URL is checked below.
            if provider in SUPPORTED_PROVIDERS and self.provider_api_key(provider) is None:
                raise ValueError(
                    f"{provider.upper()}_API_KEY is required for {provider} models "
                    "in staging/production"
                )
        return self

    @model_validator(mode="after")
    def require_langsmith_key_when_enabled(self) -> Settings:
        """Fail early rather than silently dropping traces in production-like environments."""
        if (
            self.enable_langsmith
            and self.env in {"staging", "production"}
            and (self.langsmith_api_key is None or not self.langsmith_api_key.get_secret_value())
        ):
            raise ValueError(
                "LANGSMITH_API_KEY is required when APP_ENABLE_LANGSMITH=true in staging/production"
            )
        return self

    @model_validator(mode="after")
    def validate_checkpointer(self) -> Settings:
        """Resolve `auto` and reject backends that cannot work in the configured environment."""
        if self.checkpointer == "auto":
            if self.env in {"staging", "production"}:
                raise ValueError(
                    "APP_CHECKPOINTER=auto is refused in staging/production; "
                    "set postgres, or none for a deliberately stateless deployment"
                )
            self.checkpointer = "memory"
        if self.checkpointer == "memory" and self.env in {"staging", "production"}:
            raise ValueError(
                "APP_CHECKPOINTER=memory is not durable; use postgres or none in staging/production"
            )
        if self.checkpointer == "postgres" and (
            self.postgres_dsn is None or not self.postgres_dsn.get_secret_value()
        ):
            raise ValueError("APP_POSTGRES_DSN is required when APP_CHECKPOINTER=postgres")
        if self.audit_log_enabled and self.checkpointer != "postgres":
            raise ValueError("APP_AUDIT_LOG_ENABLED needs APP_CHECKPOINTER=postgres")
        if self.checkpointer_setup_on_startup and self.env in {"staging", "production"}:
            raise ValueError(
                "APP_CHECKPOINTER_SETUP_ON_STARTUP is refused in staging/production; "
                "run `python -m neuron_agent.persistence.cli setup` as a deploy step"
            )
        return self

    @model_validator(mode="after")
    def validate_workspaces(self) -> Settings:
        """Company workspaces need stored members, verified logins and a role bound by RLS."""
        if not self.workspaces_enabled:
            return self
        if self.checkpointer != "postgres" or self.auth_mode != "jwt":
            raise ValueError(
                "APP_WORKSPACES_ENABLED needs APP_CHECKPOINTER=postgres and APP_AUTH_MODE=jwt"
            )
        if self.checkpointer_setup_on_startup:
            raise ValueError(
                "APP_CHECKPOINTER_SETUP_ON_STARTUP cannot work with APP_WORKSPACES_ENABLED: the"
                " app's role may not change the schema; run"
                " `python -m neuron_agent.persistence.cli setup` as the migrator"
            )
        return self

    @property
    def knowledge_embedding_locality_effective(self) -> ProcessingLocality:
        """Where the configured embedding provider processes document text."""
        if self.knowledge_embedding_provider == "fake":
            return "self_hosted"
        if self.knowledge_embedding_provider == "nvidia":
            return "hosted"
        return self.knowledge_embedding_locality

    @property
    def knowledge_embedding_batch_size_effective(self) -> int:
        """Texts per embedding request: the setting, else 1 for `nvidia` and 32 otherwise.

        NVIDIA's API catalog answers `500` to every request with two or more real-size chunks
        (#480), so batching there only fails ingestion after all its retries.
        """
        if self.knowledge_embedding_batch_size is not None:
            return self.knowledge_embedding_batch_size
        return 1 if self.knowledge_embedding_provider == "nvidia" else 32

    @property
    def knowledge_reranker_effective(self) -> Literal["none", "nvidia"]:
        """The reranker in use: the setting, else `nvidia` with NVIDIA embeddings and a key."""
        if self.knowledge_reranker is not None:
            return self.knowledge_reranker
        if self.knowledge_embedding_provider == "nvidia" and self.nvidia_api_key is not None:
            return "nvidia"
        return "none"

    @model_validator(mode="after")
    def validate_knowledge_embedding(self) -> Settings:
        self._check_knowledge_embedding()
        return self

    def _check_knowledge_embedding(self) -> None:
        """Refuse an embedding setup that cannot work or would send text where policy forbids.

        The endpoint is operator-configured, so it is checked here and not routed through
        `security/egress.py` (ADR 0014 security requirement 4). Errors never echo the URL.
        """
        provider = self.knowledge_embedding_provider
        if self.knowledge_enabled and self.checkpointer != "postgres":
            # Knowledge bases, documents and vectors live only in Postgres.
            raise ValueError("APP_KNOWLEDGE_ENABLED needs APP_CHECKPOINTER=postgres")
        if provider == "nvidia" and "knowledge_embedding_locality" in self.model_fields_set:
            if self.knowledge_embedding_locality != "hosted":
                raise ValueError(
                    "APP_KNOWLEDGE_EMBEDDING_LOCALITY=self_hosted is refused for the nvidia "
                    "provider: NVIDIA's API catalog is hosted"
                )
        if provider == "openai_compatible":
            url = self.knowledge_embedding_base_url
            if url is None:
                raise ValueError(
                    "APP_KNOWLEDGE_EMBEDDING_BASE_URL is required for the openai_compatible "
                    "embedding provider"
                )
            _check_operator_base_url(
                "APP_KNOWLEDGE_EMBEDDING",
                url,
                env=self.env,
                has_key=self.knowledge_embedding_api_key is not None,
            )
        if self.env not in {"staging", "production"}:
            return
        if provider == "fake":
            raise ValueError(
                "APP_KNOWLEDGE_EMBEDDING_PROVIDER=fake is refused in staging/production"
            )
        if self.knowledge_enabled and provider == "nvidia" and self.nvidia_api_key is None:
            raise ValueError(
                "APP_KNOWLEDGE_ENABLED with the nvidia embedding provider needs NVIDIA_API_KEY "
                "in staging/production"
            )
        if (
            self.knowledge_processing_policy == "self_hosted_only"
            and self.knowledge_embedding_locality_effective == "hosted"
        ):
            raise ValueError(
                "APP_KNOWLEDGE_PROCESSING_POLICY=self_hosted_only forbids the hosted "
                f"{provider} embedding provider in staging/production; configure a "
                "self-hosted openai_compatible provider (APP_KNOWLEDGE_EMBEDDING_LOCALITY="
                "self_hosted)"
            )

    @model_validator(mode="after")
    def validate_openai_compatible_chat(self) -> Settings:
        """A self-hosted chat model needs its base URL, checked like the embedding one."""
        if not any(
            identifier.partition(":")[0] == "openai_compatible"
            for identifier in (self.default_model, *self.fallback_models)
        ):
            return self
        if self.openai_compatible_base_url is None:
            raise ValueError(
                "APP_OPENAI_COMPATIBLE_BASE_URL is required for openai_compatible models"
            )
        _check_operator_base_url(
            "APP_OPENAI_COMPATIBLE",
            self.openai_compatible_base_url,
            env=self.env,
            has_key=self.provider_api_key("openai_compatible") is not None,
        )
        return self

    def knowledge_reindex_settings(self) -> Settings | None:
        """These settings with the re-index model in place of the active one, or None."""
        if self.knowledge_reindex_embedding_provider is None:
            return None
        update: dict[str, object] = {
            "knowledge_embedding_provider": self.knowledge_reindex_embedding_provider,
            "knowledge_embedding_model": self.knowledge_reindex_embedding_model,
            "knowledge_embedding_dimensions": self.knowledge_reindex_embedding_dimensions,
            "knowledge_embedding_base_url": self.knowledge_reindex_embedding_base_url,
            "knowledge_embedding_api_key": self.knowledge_reindex_embedding_api_key,
            "knowledge_embedding_locality": self.knowledge_reindex_embedding_locality,
            "knowledge_reindex_embedding_provider": None,
        }
        copy = self.model_copy(update=update)
        # `model_copy` keeps the original's set fields: an explicit locality counts as set.
        if "knowledge_reindex_embedding_locality" in self.model_fields_set:
            copy.model_fields_set.add("knowledge_embedding_locality")
        else:
            copy.model_fields_set.discard("knowledge_embedding_locality")
        return copy

    @model_validator(mode="after")
    def validate_knowledge_reindex_embedding(self) -> Settings:
        """The re-index model passes the same checks as the active one (RAG-09.04)."""
        if self.knowledge_reindex_embedding_provider is None:
            return self
        if (
            self.knowledge_reindex_embedding_model is None
            or self.knowledge_reindex_embedding_dimensions is None
        ):
            raise ValueError(
                "APP_KNOWLEDGE_REINDEX_EMBEDDING_PROVIDER needs "
                "APP_KNOWLEDGE_REINDEX_EMBEDDING_MODEL and _DIMENSIONS"
            )
        reindex = self.knowledge_reindex_settings()
        assert reindex is not None  # nosec B101
        try:
            reindex._check_knowledge_embedding()
        except ValueError as exc:
            raise ValueError(f"the re-index embedding model: {exc}") from None
        return self

    @model_validator(mode="after")
    def validate_knowledge_reranker(self) -> Settings:
        """Refuse a hosted reranker the policy forbids, or one without its key, where it counts.

        Runs after the embedding check, so an embedding setup the policy forbids is reported
        as such rather than as the reranker it implies."""
        if self.env not in {"staging", "production"} or self.knowledge_reranker_effective == "none":
            return self
        if self.knowledge_processing_policy == "self_hosted_only":
            raise ValueError(
                "APP_KNOWLEDGE_PROCESSING_POLICY=self_hosted_only forbids the hosted nvidia "
                "reranker in staging/production"
            )
        if self.knowledge_enabled and self.nvidia_api_key is None:
            raise ValueError(
                "APP_KNOWLEDGE_RERANKER=nvidia needs NVIDIA_API_KEY in staging/production"
            )
        return self

    @model_validator(mode="after")
    def refuse_development_secrets(self) -> Settings:
        """Refuse in staging/production a secret the repository's development files hold (L-07):
        every one of them contains `local-only`. The error names the setting, never the value."""
        if self.env not in {"staging", "production"}:
            return self
        secrets = {
            "APP_IDENTITY_HASH_KEY": self.identity_hash_key,
            "APP_POSTGRES_DSN": self.postgres_dsn,
            "APP_POSTGRES_MIGRATION_DSN": self.postgres_migration_dsn,
            "APP_POSTGRES_WORKER_DSN": self.postgres_worker_dsn,
            "PGPASSWORD": self.pgpassword,
        }
        for name, secret in secrets.items():
            if secret is not None and _DEVELOPMENT_MARKER in secret.get_secret_value():
                raise ValueError(
                    f"{name} holds a committed development value; set a real secret "
                    "in staging/production"
                )
        return self

    @model_validator(mode="after")
    def validate_knowledge_parser(self) -> Settings:
        """Refuse a clear-text parser URL in production: every uploaded file goes to it (L-10)."""
        url = self.knowledge_parser_url
        if self.env == "production" and url is not None and urlsplit(url).scheme != "https":
            raise ValueError("APP_KNOWLEDGE_PARSER_URL must use https in production")
        return self

    @model_validator(mode="after")
    def validate_knowledge_blobs(self) -> Settings:
        """Refuse a blob store that is missing what it needs or is not durable where it must be."""
        if self.knowledge_blob_backend == "s3":
            if self.knowledge_blob_bucket is None:
                raise ValueError("APP_KNOWLEDGE_BLOB_BUCKET is required for the s3 blob backend")
            if (self.knowledge_blob_access_key_id is None) != (
                self.knowledge_blob_secret_access_key is None
            ):
                raise ValueError(
                    "APP_KNOWLEDGE_BLOB_ACCESS_KEY_ID and APP_KNOWLEDGE_BLOB_SECRET_ACCESS_KEY "
                    "must be set together"
                )
            if self.knowledge_blob_endpoint is not None:
                parts = urlsplit(self.knowledge_blob_endpoint)
                if (
                    parts.scheme not in {"http", "https"}
                    or not parts.hostname
                    or parts.username is not None
                    or parts.password is not None
                    or parts.query
                    or parts.fragment
                ):
                    raise ValueError(
                        "APP_KNOWLEDGE_BLOB_ENDPOINT must be an http(s) URL with a host and no "
                        "credentials, query or fragment"
                    )
                if self.env in {"staging", "production"} and parts.scheme != "https":
                    raise ValueError(
                        "APP_KNOWLEDGE_BLOB_ENDPOINT must use https in staging/production"
                    )
                if _is_metadata_host(parts.hostname):
                    # Private hosts stay allowed (self-hosted MinIO); instance metadata never.
                    raise ValueError(
                        "APP_KNOWLEDGE_BLOB_ENDPOINT must not be a link-local or cloud metadata "
                        "address"
                    )
        if (
            self.knowledge_enabled
            and self.env in {"staging", "production"}
            and self.knowledge_blob_backend == "local"
            and not self.knowledge_blob_local_allowed
        ):
            raise ValueError(
                "APP_KNOWLEDGE_BLOB_BACKEND=local is refused in staging/production unless "
                "APP_KNOWLEDGE_BLOB_LOCAL_ALLOWED=true (one node with a persistent volume); "
                "use s3"
            )
        if (
            self.knowledge_enabled
            and self.env in {"staging", "production"}
            and self.knowledge_blob_backend == "local"
            and not Path(self.knowledge_blob_root).is_absolute()
        ):
            # A relative root follows the working directory, which is rarely the volume.
            raise ValueError(
                "APP_KNOWLEDGE_BLOB_ROOT must be an absolute path in staging/production"
            )
        return self

    @model_validator(mode="after")
    def validate_fake_model_settings(self) -> Settings:
        """The fake model's latency settings exist for load tests, never for a deployment."""
        if self.env in {"staging", "production"} and (
            self.fake_model_ttft_ms
            or self.fake_model_tokens_per_second
            or self.fake_model_output_tokens is not None
        ):
            raise ValueError("APP_FAKE_MODEL_* settings are refused in staging/production")
        return self

    @model_validator(mode="after")
    def validate_limits_backend(self) -> Settings:
        """Resolve `auto`; a Postgres guard store needs a DSN whatever the checkpointer is."""
        if self.limits_backend == "auto":
            if self.env in {"staging", "production"}:
                raise ValueError(
                    "APP_LIMITS_BACKEND=auto is refused in staging/production; "
                    "set postgres or memory explicitly"
                )
            self.limits_backend = "memory"
        if self.limits_backend == "memory" and self.env == "production":
            raise ValueError(
                "APP_LIMITS_BACKEND=memory is refused in production: per-process guards "
                "are not shared across replicas; use postgres"
            )
        if self.limits_backend == "postgres" and (
            self.postgres_dsn is None or not self.postgres_dsn.get_secret_value()
        ):
            raise ValueError("APP_POSTGRES_DSN is required when APP_LIMITS_BACKEND=postgres")
        if self.data_gateway_url and self.data_gateway_timeout_seconds > self.run_timeout_seconds:
            raise ValueError(
                "APP_DATA_GATEWAY_TIMEOUT_SECONDS must not exceed APP_RUN_TIMEOUT_SECONDS: the run "
                "ends first and the data tool's answer is lost"
            )
        if (
            self.limits_backend == "postgres"
            and self.user_token_budget_window_seconds < self.run_timeout_seconds + 15
        ):
            raise ValueError(
                "APP_USER_TOKEN_BUDGET_WINDOW_SECONDS must be at least "
                "APP_RUN_TIMEOUT_SECONDS + 15 when APP_LIMITS_BACKEND=postgres"
            )
        return self

    @model_validator(mode="after")
    def validate_database_roles(self) -> Settings:
        """Production runs the web process and `setup` as different database users.

        Staging may use one role (ADR 0008 decision 17, free plans); production may not. The
        error never carries a DSN or a user name.
        """
        if self.env != "production" or not self.postgres_dsn or not self.postgres_migration_dsn:
            return self
        try:
            users = [
                conninfo_to_dict(dsn.get_secret_value()).get("user")
                for dsn in (self.postgres_dsn, self.postgres_migration_dsn)
            ]
        except Exception:  # noqa: BLE001 - driver messages can echo the DSN
            raise ValueError(
                "APP_POSTGRES_DSN or APP_POSTGRES_MIGRATION_DSN is not valid"
            ) from None
        if users[0] == users[1]:
            raise ValueError(
                "APP_POSTGRES_DSN and APP_POSTGRES_MIGRATION_DSN must use different database "
                "users in production (the runtime user must not own the schema)"
            )
        return self

    @field_validator(
        "identity_assertion_key",
        "identity_assertion_issuer",
        "data_gateway_url",
        "data_gateway_service_token",
        "data_gateway_deletion_key",
        "mcp_token_exchange_url",
        "mcp_token_exchange_client_id",
        "mcp_token_exchange_client_secret",
        mode="before",
    )
    @classmethod
    def _empty_assertion_setting_is_unset(cls, value: object) -> object:
        # `.env.example` lists them empty; empty means "not configured", not an invalid key.
        return None if value == "" else value

    @model_validator(mode="after")
    def validate_identity_assertion(self) -> Settings:
        """A usable ES256 key and an issuer together, or neither (DG-01.04)."""
        from neuron_agent.security.identity_assertion import load_private_key, load_public_key

        if self.identity_assertion_key is None:
            if self.identity_assertion_previous_public_keys:
                raise ValueError("APP_IDENTITY_ASSERTION_PREVIOUS_PUBLIC_KEYS needs a current key")
            return self
        try:
            load_private_key(self.identity_assertion_key.get_secret_value())
            for pem in self.identity_assertion_previous_public_keys:
                load_public_key(pem)
        except (ValueError, TypeError, UnsupportedAlgorithm) as exc:
            raise ValueError(
                "APP_IDENTITY_ASSERTION_KEY must be an EC P-256 private key in PEM, and each "
                "previous key an EC P-256 public key"
            ) from exc
        issuer = self.identity_assertion_issuer
        if not issuer:
            raise ValueError("APP_IDENTITY_ASSERTION_ISSUER is required with the assertion key")
        if self.env in {"staging", "production"} and not issuer.startswith(_HTTPS):
            raise ValueError("APP_IDENTITY_ASSERTION_ISSUER must use HTTPS in staging/production")
        return self

    @model_validator(mode="after")
    def validate_data_gateway(self) -> Settings:
        """The gateway's URL comes with a way to prove who is asking, or not at all."""
        url = self.data_gateway_url
        if self.workspace_data_sources_enabled and (url is None or self.auth_mode != "jwt"):
            raise ValueError(
                "APP_WORKSPACE_DATA_SOURCES_ENABLED needs APP_DATA_GATEWAY_URL and "
                "APP_AUTH_MODE=jwt"
            )
        self._validate_deletion_key()
        if url is None:
            return self
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
            or _is_metadata_host(parts.hostname)
        ):
            raise ValueError("APP_DATA_GATEWAY_URL must be an http(s) origin, nothing more")
        if self.env in {"staging", "production"} and parts.scheme != "https":
            raise ValueError("APP_DATA_GATEWAY_URL must use https in staging/production")
        token = self.data_gateway_service_token
        if token is None or len(token.get_secret_value()) < 32:
            raise ValueError("APP_DATA_GATEWAY_SERVICE_TOKEN (32+ characters) is required")
        # The `prune` job has only its own key: with the other one it could speak for any user.
        if self.identity_assertion_key is None and (
            self.data_gateway_deletion_key is None or self.workspace_data_sources_enabled
        ):
            raise ValueError("the Data Gateway needs APP_IDENTITY_ASSERTION_KEY and _ISSUER")
        return self

    def _validate_deletion_key(self) -> None:
        from neuron_agent.security.identity_assertion import load_private_key

        if self.data_gateway_deletion_key is None:
            return
        if self.data_gateway_url is None or not self.identity_assertion_issuer:
            raise ValueError(
                "APP_DATA_GATEWAY_DELETION_KEY needs APP_DATA_GATEWAY_URL and "
                "APP_IDENTITY_ASSERTION_ISSUER"
            )
        try:
            key = load_private_key(self.data_gateway_deletion_key.get_secret_value())
        except (ValueError, TypeError, UnsupportedAlgorithm) as exc:
            raise ValueError(
                "APP_DATA_GATEWAY_DELETION_KEY must be an EC P-256 private key in PEM"
            ) from exc
        if self.identity_assertion_key is not None:
            other = load_private_key(self.identity_assertion_key.get_secret_value())
            if key.private_numbers() == other.private_numbers():
                raise ValueError(
                    "APP_DATA_GATEWAY_DELETION_KEY must not be APP_IDENTITY_ASSERTION_KEY"
                )

    @model_validator(mode="after")
    def validate_mcp_token_exchange(self) -> Settings:
        """All three settings or none, and only where callers have a verified token."""
        url = self.mcp_token_exchange_url
        values = (url, self.mcp_token_exchange_client_id, self.mcp_token_exchange_client_secret)
        if not any(values):
            return self
        if url is None or not all(values):
            raise ValueError(
                "APP_MCP_TOKEN_EXCHANGE_URL, _CLIENT_ID and _CLIENT_SECRET go together"
            )
        if self.auth_mode != "jwt":
            raise ValueError("APP_MCP_TOKEN_EXCHANGE_URL needs APP_AUTH_MODE=jwt")
        parts = urlsplit(url)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
            or _is_metadata_host(parts.hostname)
        ):
            raise ValueError("APP_MCP_TOKEN_EXCHANGE_URL must be the http(s) token endpoint")
        if parts.scheme != "https" and self.env not in {"development", "test"}:
            raise ValueError("APP_MCP_TOKEN_EXCHANGE_URL must use https in staging/production")
        return self

    @model_validator(mode="after")
    def validate_flint(self) -> Settings:
        """Microsoft's Flint endpoint only in development and test; the sidecar by its URL."""
        if self.flint_endpoint == "hosted" and self.env in {"staging", "production"}:
            raise ValueError(
                "APP_FLINT_ENDPOINT=hosted sends cited rows to a third party; "
                "use self or off in staging/production"
            )
        if self.flint_endpoint != "self":
            return self
        # A trusted operator value: the sidecar's own network (`charts`, internal) is the control,
        # so private addresses are allowed; the hostname check only refuses metadata services.
        if self.flint_url is None:
            raise ValueError("APP_FLINT_ENDPOINT=self needs APP_FLINT_URL, the sidecar's MCP URL")
        parts = urlsplit(self.flint_url)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or _is_metadata_host(parts.hostname)
        ):
            raise ValueError("APP_FLINT_URL must be an http(s) URL with no credentials")
        # As for the parser (L-10): every cited result's rows go to it.
        if self.env == "production" and parts.scheme != "https":
            raise ValueError("APP_FLINT_URL must use https in production")
        return self

    @property
    def unauthenticated_by_default(self) -> bool:
        """Nobody chose `APP_AUTH_MODE=none`: a server must refuse to serve everyone."""
        return self.auth_mode == "none" and "auth_mode" not in self.model_fields_set

    @model_validator(mode="after")
    def validate_authentication(self) -> Settings:
        """Require a complete and safe JWT configuration outside local mode."""
        if self.auth_mode == "none":
            if self.env in {"staging", "production"}:
                raise ValueError("APP_AUTH_MODE=none is only allowed in development and test")
            if self.env != "development" and not _is_loopback_bind(self.host):
                raise ValueError(
                    "APP_AUTH_MODE=none must not bind a non-loopback APP_HOST outside "
                    "development; use APP_AUTH_MODE=jwt or APP_HOST=127.0.0.1"
                )
            return self

        if not self.auth_issuer:
            raise ValueError("APP_AUTH_ISSUER is required when APP_AUTH_MODE=jwt")
        if not self.auth_audience:
            raise ValueError("APP_AUTH_AUDIENCE is required when APP_AUTH_MODE=jwt")
        if not self.auth_jwks_url:
            raise ValueError("APP_AUTH_JWKS_URL is required when APP_AUTH_MODE=jwt")
        if self.env != "development" and not self.auth_jwks_url.startswith(_HTTPS):
            raise ValueError("APP_AUTH_JWKS_URL must use HTTPS outside development")
        if self.env in {"staging", "production"} and _is_internal_host(self.auth_jwks_url):
            raise ValueError(
                "APP_AUTH_JWKS_URL must not point at a local, private or otherwise "
                "non-public host in staging/production"
            )
        if not self.auth_algorithms or any(
            algorithm not in {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512"}
            for algorithm in self.auth_algorithms
        ):
            raise ValueError("APP_AUTH_ALGORITHMS must contain only allowed asymmetric algorithms")
        if self.identity_hash_key is None or len(self.identity_hash_key.get_secret_value()) < 32:
            raise ValueError("APP_IDENTITY_HASH_KEY must be at least 32 characters in JWT mode")
        return self

    @model_validator(mode="after")
    def validate_http_surface(self) -> Settings:
        """Resolve the docs default and reject origins and hosts that can't be safe or match."""
        if self.expose_api_docs is None:
            self.expose_api_docs = self.env in {"development", "test"}
        for origin in self.cors_allowed_origins:
            if origin == "*":
                raise ValueError(
                    "APP_CORS_ALLOWED_ORIGINS must not contain '*': requests carry credentials "
                    "in the Authorization header, so list each trusted origin explicitly"
                )
            if not _ORIGIN_PATTERN.fullmatch(origin):
                raise ValueError(
                    f"APP_CORS_ALLOWED_ORIGINS entry {origin!r} must be a lowercase "
                    "scheme://host[:port] origin with no path or trailing slash"
                )
        for host in self.allowed_hosts:
            if not _HOST_PATTERN.fullmatch(host):
                raise ValueError(
                    f"APP_ALLOWED_HOSTS entry {host!r} must be a lowercase hostname with no "
                    "scheme or port, optionally starting with '*.'"
                )
        return self

    @model_validator(mode="after")
    def validate_production_profile(self) -> Settings:
        """Refuse the remaining unsafe staging/production settings (ADR 0008 decision 9).

        Errors name settings, never values: a DSN or an approval record is not echoed.
        """
        if self.env not in {"staging", "production"}:
            return self
        production = self.env == "production"
        if self.memory_enabled and self.checkpointer != "postgres":
            # Memories must outlive a restart, and the tools that write them wait for an approval,
            # which a run can only do where its state is saved (ADR 0009).
            raise ValueError(
                "APP_MEMORY_ENABLED needs APP_CHECKPOINTER=postgres in staging/production"
            )
        if not self.allowed_hosts:
            raise ValueError(
                "APP_ALLOWED_HOSTS must list the served hostnames in staging/production"
            )
        if "trusted_proxies" not in self.model_fields_set:
            raise ValueError(
                "APP_TRUSTED_PROXIES must be set in staging/production "
                "(an explicit [] means no trusted proxy)"
            )
        for name, proxies in (
            ("APP_TRUSTED_PROXIES", self.trusted_proxies),
            ("APP_CLOUDFLARE_PROXIES", self.cloudflare_proxies),
        ):
            for proxy in proxies:
                try:
                    network = ipaddress.ip_network(proxy.strip(), strict=False)
                except ValueError:
                    raise ValueError(
                        f"{name} contains an entry that is not an IP address or CIDR range"
                    ) from None
                if network.prefixlen < (8 if network.version == 4 else 16):
                    raise ValueError(
                        f"{name} must not contain a range broader than /8 (IPv4) or /16 (IPv6)"
                    )
        for host in self.allowed_hosts:
            if host == "*" or (host.startswith("*.") and host.count(".") < 2):
                raise ValueError(
                    "APP_ALLOWED_HOSTS must not contain '*' or a wildcard over a whole "
                    "top-level domain in staging/production"
                )
        if not self.rate_limit_enabled:
            raise ValueError("APP_RATE_LIMIT_ENABLED=false is refused in staging/production")
        # Staging may use `require` (ADR 0008 decision 17, free-plan Render); production may not.
        required_sslmode = "verify-full" if production else "require"
        for name, dsn in (
            ("APP_POSTGRES_DSN", self.postgres_dsn),
            ("APP_POSTGRES_MIGRATION_DSN", self.postgres_migration_dsn),
            ("APP_POSTGRES_WORKER_DSN", self.postgres_worker_dsn),
        ):
            if dsn is not None and dsn.get_secret_value():
                self._require_sslmode(name, dsn, required_sslmode)
        if production and self.expose_api_docs:
            raise ValueError("APP_EXPOSE_API_DOCS=true is refused in production")
        if production and not self.hsts_max_age_seconds:
            raise ValueError(
                "APP_HSTS_MAX_AGE_SECONDS must be greater than 0 in production "
                "(the API is served over TLS only)"
            )
        if production and not self.auth_require_typ:
            # Without it any token for this audience is accepted, an ID token included (L-06).
            raise ValueError(
                "APP_AUTH_REQUIRE_TYP=true is required in production (accept RFC 9068 access "
                "tokens only)"
            )
        if (
            production
            and self.langsmith_content_approved
            and not (self.langsmith_content_approval_record or "").strip()
        ):
            raise ValueError(
                "APP_LANGSMITH_CONTENT_APPROVED=true in production needs "
                "APP_LANGSMITH_CONTENT_APPROVAL_RECORD naming the approval record"
            )
        return self

    @staticmethod
    def _require_sslmode(name: str, dsn: SecretStr, minimum: str) -> None:
        try:
            # libpq's default when the DSN says nothing is `prefer`, which allows plaintext.
            sslmode = conninfo_to_dict(dsn.get_secret_value()).get("sslmode") or "prefer"
        except Exception:  # noqa: BLE001 - driver messages can echo the DSN
            raise ValueError(f"{name} is not valid") from None
        if _SSLMODE_RANK.get(str(sslmode), -1) < _SSLMODE_RANK[minimum]:
            raise ValueError(f"{name} must set sslmode={minimum} or stronger in this environment")

    @model_validator(mode="after")
    def validate_telemetry_transport(self) -> Settings:
        """OTLP credentials must not leave the host in clear text outside development/test."""
        endpoint = self.otel_exporter_otlp_endpoint
        headers = (
            self.otel_exporter_otlp_headers,
            self.otel_exporter_otlp_traces_headers,
            self.otel_exporter_otlp_metrics_headers,
        )
        if (
            self.env in {"staging", "production"}
            and any(value is not None and value.get_secret_value() for value in headers)
            and not endpoint.startswith(_HTTPS)
            and urlsplit(endpoint).hostname not in {"localhost", "127.0.0.1", "::1"}
        ):
            raise ValueError(
                "OTEL_EXPORTER_OTLP_ENDPOINT must use HTTPS when OTEL_EXPORTER_OTLP_HEADERS "
                "(or its _TRACES_/_METRICS_ form) is set in staging/production, unless the "
                "Collector is on loopback"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached settings for application wiring."""
    return Settings()
