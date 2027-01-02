# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0

"""Settings of the `neuron-data-gateway` process (ADR 0016, DG-01.03).

Separate from `Settings`: the gateway is its own process and never sees the API's settings,
and the API never sees the gateway's database credentials.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, IPvAnyNetwork, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from neuron_agent import __version__
from neuron_agent.config.settings import Environment

_CONFIG = SettingsConfigDict(
    env_prefix="APP_DATA_GATEWAY_",
    env_file=".env",
    env_file_encoding="utf-8",
    extra="ignore",
    hide_input_in_errors=True,
)


_SOURCES_KEY = "_sources_key_"


def _read_secret(folder: Path | None, name: str) -> SecretStr | None:
    if folder is not None and (folder / name).is_file():
        value = (folder / name).read_text(encoding="utf-8").strip()
        return SecretStr(value) if value else None
    return None


def _login_password(folder: Path | None, source_id: str, login: str) -> SecretStr | None:
    """None too when the file cannot be read: that is one source's fault, not the gateway's."""
    try:
        return _read_secret(folder, f"{source_id}__{login}")
    except (OSError, UnicodeDecodeError):
        return None


class DataGatewaySettings(BaseSettings):
    """Environment-backed settings, prefix `APP_DATA_GATEWAY_`."""

    model_config = _CONFIG

    name: str = "neuron-data-gateway"
    version: str = __version__
    env: Environment = Field(
        default="development", validation_alias=AliasChoices("APP_DATA_GATEWAY_ENV", "APP_ENV")
    )
    # Loopback unless set: only Neuron's API process should reach the gateway.
    host: str = "127.0.0.1"
    port: int = Field(default=8100, ge=1, le=65_535)
    log_level: str = "INFO"
    # Its own certificate and key (PEM files): it then serves https, which Neuron requires of it
    # in staging and production; and so do they of it.
    tls_cert_file: Path | None = None
    tls_key_file: Path | None = None
    # Who may call (DG-01.05): Neuron's service token, and where its identity assertions come
    # from. Without all three every `/v1` request is refused; staging and production refuse to
    # start without them.
    service_token: SecretStr | None = None
    assertion_issuer: str | None = None
    assertion_jwks_url: str | None = None
    jwks_cache_seconds: int = Field(default=300, ge=1, le=86_400)
    # The public key (PEM) of the job that deletes a closed company's sources (ADR 0024 decision
    # 11). Without it that job is refused, and such a company's deletion does not finish.
    deletion_public_key: str | None = None
    # `ask` and `query_metric` calls running at once, in all and per user: a call past either is
    # refused at once. Below the thread pool's 40, so authentication and health keep threads.
    max_concurrent_calls: int = Field(default=16, ge=1, le=32)
    max_concurrent_calls_per_user: int = Field(default=4, ge=1, le=32)
    # Sources and the data roles each scope maps to (a JSON file; `data_gateway/sources.py`).
    sources_file: Path | None = None
    # Data-role login passwords (DG-01.07): one file `<source_id>__<login>` per login in this
    # directory, a mounted secret. Never in an environment variable or a `.env` file, which
    # Neuron's API process could share.
    secrets_dir: Path | None = None
    # The audit table (DG-01.13): a libpq DSN with no password. The password is the secret file
    # `_audit_password`, and the key that hashes subjects is `_audit_subject_key` (names no
    # source login can take). Staging and production refuse to start without all three.
    audit_dsn: str | None = None
    # The `baseline` engine behind `ask` (DG-01.09): an OpenAI-compatible endpoint and model. Its
    # key is the secret file `_engine_api_key`. Without all three, `ask` answers `disabled`. The
    # timeout covers all of one request's model calls together (DG-02.12), which `ask` makes at
    # once (DG-02.13).
    engine_base_url: str | None = None
    engine_model: str | None = None
    engine_timeout_seconds: float = Field(default=45.0, gt=0, le=120)
    # `off` asks the engine's model not to reason first (DG-02.17), with the chat template's
    # `enable_thinking: false`, which NVIDIA's endpoint and vLLM accept. A reasoning model took
    # 30 to 100 s a call and timed out; with it off, 2 to 10 s. `default` sends nothing extra.
    engine_reasoning: Literal["default", "off"] = "default"
    # Whether `ask` may replace a value no row holds with the one stored value that differs from it
    # only in letter case or a plural "s" (DG-05.16), instead of refusing the question: on the
    # operator's sources, and on workspaces' own (the owner's choice, 2026-12-30).
    match_spelling: bool = False
    workspace_match_spelling: bool = True
    # With the spelling setting on, also take a company's full stored name for the name asked:
    # "PayPal" finds "Paypal Holdings, Inc" (DG-05.21): on the operator's sources, and on
    # workspaces' own.
    match_names: bool = False
    workspace_match_names: bool = True
    # `ask` asks the model once more when it compared a value with a column that does not hold it,
    # naming the columns that do (DG-05.18). One more model call for such a question. On the
    # operator's sources, and on workspaces' own (the owner's choice, 2026-12-30).
    other_columns: bool = False
    workspace_other_columns: bool = True
    # `ask` asks the model once more when it refused a question as not in the data, naming the
    # columns that hold words of the question (DG-05.22). One more model call for such a question.
    # On the operator's sources, and on workspaces' own (the owner's choice, 2026-12-30).
    question_words: bool = False
    workspace_question_words: bool = True
    # `ask` refuses a question as not in the data when its period lies wholly before or after the
    # rows the caller can see, instead of answering zero (DG-05.23): on the operator's sources,
    # and on workspaces' own.
    check_dates: bool = False
    workspace_check_dates: bool = True
    # When the question names a year and the SQL holds none, `ask` asks the model once more, and
    # refuses when the year is still left out (#1020, A14): on the operator's sources, and on
    # workspaces' own.
    check_years: bool = False
    workspace_check_years: bool = True
    # When the user's own words only ask for a judgement ("Are we losing good people?"), the
    # figures that the model asks for instead are answered, not refused (#1020, A3). One more
    # short model call for such words. On the operator's sources, and on workspaces' own.
    opinions: bool = False
    workspace_opinions: bool = True
    # A division between two whole numbers keeps its decimals, which PostgreSQL drops (#1020): on
    # the operator's sources, and on workspaces' own.
    exact_division: bool = False
    workspace_exact_division: bool = True
    # Rows with no date to limit, such as an overdue course in `completed_on`, are answered without
    # the period, and the answer says so (#1020): on the operator's sources, and on workspaces' own.
    blank_dates: bool = False
    workspace_blank_dates: bool = True
    # A statement that looks up a table and never uses it is asked for once more, then refused
    # (#1020): on the operator's sources, and on workspaces' own.
    check_joins: bool = False
    workspace_check_joins: bool = True
    # The model that writes the SQL is given every value of the columns that a workspace's owner,
    # admin or person agreed to share (DG-05.25). Off, nobody can share any.
    workspace_list_values: bool = False
    # A workspace's own definitions, such as who counts as a leaver, go to that model too (ADR 0024
    # decision 17). Off, none is sent, whatever they wrote.
    workspace_definitions: bool = True
    # Auto Ontology's gateway for engine `t4` (DG-03.01): an origin with no path. Its viewer API
    # token is the secret file `_auto_ontology_api_key`. Its agent takes several model calls,
    # and on a rate-limited free tier minutes (D36).
    # `baseline` (the default) or `t4` (DG-03.02): `t4` answers on the sources that name an Auto
    # Ontology database; every other source keeps the baseline.
    engine: Literal["baseline", "t4"] = "baseline"
    auto_ontology_url: str | None = None
    auto_ontology_timeout_seconds: float = Field(default=300.0, gt=0, le=900)
    # Workspaces' own sources (ADR 0024 decision 2; `deploy/data_gateway/sources.sql`): a DSN with
    # no password, which is the secret file `_sources_password`. Each key that encrypts customers'
    # passwords is a secret file `_sources_key_<id>` of 64 hex digits; `sources_key_id` names the
    # one that writes.
    sources_dsn: str | None = None
    sources_key_id: str | None = None
    # Workspaces' own databases (ADR 0024 decision 6). Networks never connected to, as a JSON list
    # of CIDRs: your own systems on public addresses. Private addresses are refused anyway, unless
    # allowed for local tests, with which staging and production refuse to start.
    workspace_refused_networks: list[IPvAnyNetwork] = Field(default_factory=list)
    workspace_allow_private_addresses: bool = False

    @field_validator(
        "service_token",
        "assertion_issuer",
        "assertion_jwks_url",
        "deletion_public_key",
        "audit_dsn",
        "engine_base_url",
        "engine_model",
        "auto_ontology_url",
        "sources_dsn",
        "sources_key_id",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        return None if value == "" else value

    def login_password(self, source_id: str, login: str) -> SecretStr | None:
        return _login_password(self.secrets_dir, source_id, login)

    def _secret(self, name: str) -> SecretStr | None:
        return _read_secret(self.secrets_dir, name)

    def audit_password(self) -> SecretStr | None:
        return self._secret("_audit_password")

    def engine_api_key(self) -> SecretStr | None:
        return self._secret("_engine_api_key")

    def auto_ontology_api_key(self) -> SecretStr | None:
        return self._secret("_auto_ontology_api_key")

    def sources_password(self) -> SecretStr | None:
        return self._secret("_sources_password")

    def sources_keys(self) -> dict[str, SecretStr]:
        """By ID. One that is empty stays, and is refused with any other that is too short."""
        if self.secrets_dir is None:
            return {}
        return {
            path.name.removeprefix(_SOURCES_KEY): _read_secret(self.secrets_dir, path.name)
            or SecretStr("")
            for path in self.secrets_dir.glob(f"{_SOURCES_KEY}*")
        }

    def audit_subject_key(self) -> SecretStr | None:
        key = self._secret("_audit_subject_key")
        return key if key is not None and len(key.get_secret_value()) >= 32 else None

    @property
    def auth_configured(self) -> bool:
        return bool(self.service_token and self.assertion_issuer and self.assertion_jwks_url)

    @model_validator(mode="after")
    def _require_auth_outside_development(self) -> DataGatewaySettings:
        if self.service_token is not None and len(self.service_token.get_secret_value()) < 32:
            raise ValueError("APP_DATA_GATEWAY_SERVICE_TOKEN must be at least 32 characters")
        if (self.tls_cert_file is None) != (self.tls_key_file is None):
            raise ValueError(
                "APP_DATA_GATEWAY_TLS_CERT_FILE and APP_DATA_GATEWAY_TLS_KEY_FILE go together"
            )
        if self.env in {"staging", "production"}:
            if self.workspace_allow_private_addresses:
                raise ValueError(
                    "APP_DATA_GATEWAY_WORKSPACE_ALLOW_PRIVATE_ADDRESSES is for local tests only"
                )
            if not self.auth_configured:
                raise ValueError(
                    "the Data Gateway needs APP_DATA_GATEWAY_SERVICE_TOKEN, "
                    "APP_DATA_GATEWAY_ASSERTION_ISSUER and APP_DATA_GATEWAY_ASSERTION_JWKS_URL "
                    "in staging/production"
                )
            url = urlsplit(str(self.assertion_jwks_url))
            if url.scheme != "https" or not url.hostname:
                raise ValueError("APP_DATA_GATEWAY_ASSERTION_JWKS_URL must be an HTTPS URL")
            if not (self.audit_dsn and self.audit_password() and self.audit_subject_key()):
                raise ValueError(
                    "the Data Gateway needs APP_DATA_GATEWAY_AUDIT_DSN and the secret files "
                    "_audit_password and _audit_subject_key (32+ characters) in "
                    "staging/production"
                )
            if (
                self.engine_base_url is not None
                and urlsplit(self.engine_base_url).scheme != "https"
            ):
                raise ValueError("APP_DATA_GATEWAY_ENGINE_BASE_URL must be an HTTPS URL")
            if self.tls_cert_file is None:
                raise ValueError(
                    "the Data Gateway needs APP_DATA_GATEWAY_TLS_CERT_FILE and "
                    "APP_DATA_GATEWAY_TLS_KEY_FILE in staging/production: Neuron calls it over "
                    "https"
                )
        elif self.assertion_jwks_url is not None:
            url = urlsplit(self.assertion_jwks_url)
            if url.scheme not in {"http", "https"} or not url.hostname:
                raise ValueError("APP_DATA_GATEWAY_ASSERTION_JWKS_URL must be an HTTP(S) URL")
        return self

    @model_validator(mode="after")
    def _auto_ontology_is_an_origin(self) -> DataGatewaySettings:
        if self.auto_ontology_url is None:
            return self
        url = urlsplit(self.auto_ontology_url)
        schemes = {"https"} if self.env in {"staging", "production"} else {"http", "https"}
        if url.scheme not in schemes or not url.hostname or url.path not in {"", "/"}:
            raise ValueError(
                "APP_DATA_GATEWAY_AUTO_ONTOLOGY_URL must be an origin with no path "
                "(HTTPS in staging/production)"
            )
        if url.query or url.fragment or url.username or url.password:
            raise ValueError("APP_DATA_GATEWAY_AUTO_ONTOLOGY_URL must be an origin with no path")
        return self


class SourceCommandSettings(BaseSettings):
    """What the operator's commands on a source read (`check-source`, `draft-source`), same
    prefix. Apart from the server's settings, so they run where its other secrets are not
    mounted."""

    model_config = _CONFIG

    env: Environment = Field(
        default="development", validation_alias=AliasChoices("APP_DATA_GATEWAY_ENV", "APP_ENV")
    )
    sources_file: Path | None = None
    secrets_dir: Path | None = None

    def login_password(self, source_id: str, login: str) -> SecretStr | None:
        return _login_password(self.secrets_dir, source_id, login)


class DraftVerifiedSettings(SourceCommandSettings):
    """What `neuron-data-gateway draft-verified` reads (DG-04.04)."""

    # A DSN with no password for the login `gateway_audit_reader`, which may only call
    # `gateway_audit.answer_matches()`. Its password is the secret file `_audit_reader_password`,
    # mounted where the command runs, never in the gateway's own container. Outside staging and
    # production the DSN's TLS is not checked (a local database). The server never reads either.
    audit_reader_dsn: str | None = None

    @field_validator("audit_reader_dsn", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        return None if value == "" else value

    def audit_reader_password(self) -> SecretStr | None:
        return _read_secret(self.secrets_dir, "_audit_reader_password")


@lru_cache
def get_data_gateway_settings() -> DataGatewaySettings:
    return DataGatewaySettings()
