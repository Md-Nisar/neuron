# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""Writes one environment file per Neuron process for the local assessment stack.

    python stack.py <runtime directory>      (after load.py; reads NVIDIA_API_KEY)

Each process gets only its own secrets. Local use only: the database passwords are the
repository's throwaway ones. Limits are raised where a free-tier model would otherwise measure
the provider (`APP_RUN_TIMEOUT_SECONDS`, retries, token budget); no access control is changed.
"""

from __future__ import annotations

import json
import os
import secrets
import shlex
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from personas import permissions

MODEL = os.environ.get("ASSESS_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")
KC = "http://localhost:8180/realms/neuron"
PG = "postgresql://{}@127.0.0.1:5433/neuron?sslmode=disable"
EMBED = {
    "APP_KNOWLEDGE_EMBEDDING_PROVIDER": "openai_compatible",
    "APP_KNOWLEDGE_EMBEDDING_MODEL": "Qwen/Qwen3-Embedding-0.6B",
    "APP_KNOWLEDGE_EMBEDDING_DIMENSIONS": "1024",
    "APP_KNOWLEDGE_EMBEDDING_BASE_URL": "http://127.0.0.1:8085/v1",
    "APP_KNOWLEDGE_EMBEDDING_LOCALITY": "self_hosted",
    "APP_KNOWLEDGE_PROCESSING_POLICY": "self_hosted_only",
    "APP_KNOWLEDGE_EMBEDDING_BATCH_SIZE": "16",
    "APP_KNOWLEDGE_EMBEDDING_TIMEOUT_SECONDS": "120",
}  # a CPU-only embedder


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    key = (
        ec.generate_private_key(ec.SECP256R1())
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        .decode()
    )
    service = secrets.token_urlsafe(32)
    blobs = out / "blobs"
    blobs.mkdir(exist_ok=True)
    engine_key = out / "secrets" / "_engine_api_key"
    engine_key.touch(0o600)
    engine_key.write_text(os.environ["NVIDIA_API_KEY"])
    api = {
        "APP_ENV": "development",
        "APP_HOST": "127.0.0.1",
        "APP_PORT": "8000",
        "APP_CORS_ALLOWED_ORIGINS": '["http://localhost:5173"]',  # `make web-dev`
        "APP_AUTH_MODE": "jwt",
        "APP_AUTH_ISSUER": KC,
        "APP_AUTH_AUDIENCE": "neuron-api",
        "APP_AUTH_JWKS_URL": f"{KC}/protocol/openid-connect/certs",
        "APP_AUTH_ALGORITHMS": '["RS256"]',
        "APP_AUTH_ROLE_PERMISSIONS": json.dumps(permissions()),
        "APP_AUTH_EMPLOYEE_ID_CLAIM": "employee_id",
        "APP_IDENTITY_HASH_KEY": secrets.token_urlsafe(32),
        "APP_CHECKPOINTER": "postgres",
        "APP_CHECKPOINTER_SETUP_ON_STARTUP": "false",
        "APP_POSTGRES_DSN": PG.format("neuron_app"),
        "PGPASSWORD": "app-local-only",
        "APP_WORKSPACES_ENABLED": "true",
        "APP_WORKSPACE_TOKEN_BUDGET": "10000000",
        "APP_KNOWLEDGE_ENABLED": "true",
        "APP_KNOWLEDGE_BLOB_ROOT": str(blobs),
        "APP_KNOWLEDGE_SHARING_ROLES": '["hr-executive","hrbp","chro","payroll-admin"]',
        **EMBED,
        "APP_DEFAULT_MODEL": f"nvidia:{MODEL}",
        "NVIDIA_API_KEY": os.environ["NVIDIA_API_KEY"],
        "APP_USER_TOKEN_BUDGET": "10000000",
        "APP_RUN_TIMEOUT_SECONDS": "300",
        "APP_PROVIDER_MAX_RETRIES": "4",
        "APP_REQUEST_TIMEOUT_SECONDS": "55",
        "APP_IDENTITY_ASSERTION_KEY": key,
        "APP_IDENTITY_ASSERTION_ISSUER": "http://127.0.0.1:8000",
        "APP_DATA_GATEWAY_URL": "http://127.0.0.1:8100",
        "APP_DATA_GATEWAY_SERVICE_TOKEN": service,
        "APP_DATA_GATEWAY_TIMEOUT_SECONDS": "110",
    }
    files = {
        "api": api,
        "setup": {
            **{k: v for k, v in api.items() if k != "NVIDIA_API_KEY"},
            "APP_POSTGRES_MIGRATION_DSN": PG.format("neuron_migrator"),
            "PGPASSWORD": "migrator-local-only",
        },
        "worker": {
            "APP_ENV": "development",
            "APP_POSTGRES_WORKER_DSN": PG.format("neuron_worker"),
            "PGPASSWORD": "worker-local-only",
            "APP_KNOWLEDGE_BLOB_ROOT": str(blobs),
            "APP_KNOWLEDGE_PARSER_URL": "http://127.0.0.1:5001",
            **EMBED,
        },
        "gateway": {
            "APP_DATA_GATEWAY_ENV": "development",
            "APP_DATA_GATEWAY_SERVICE_TOKEN": service,
            "APP_DATA_GATEWAY_ASSERTION_ISSUER": "http://127.0.0.1:8000",
            "APP_DATA_GATEWAY_ASSERTION_JWKS_URL": "http://127.0.0.1:8000/.well-known/jwks.json",
            "APP_DATA_GATEWAY_SOURCES_FILE": str(out / "sources.json"),
            "APP_DATA_GATEWAY_SECRETS_DIR": str(out / "secrets"),
            "APP_DATA_GATEWAY_ENGINE_BASE_URL": "https://integrate.api.nvidia.com/v1",
            "APP_DATA_GATEWAY_ENGINE_MODEL": MODEL,
            "APP_DATA_GATEWAY_ENGINE_TIMEOUT_SECONDS": "90",
            "APP_DATA_GATEWAY_ENGINE_REASONING": "off",
        },
    }
    for name, env in files.items():
        path = out / f"{name}.env"
        path.touch(0o600)
        path.write_text("".join(f"export {k}={shlex.quote(v)}\n" for k, v in env.items()))
    print("wrote", ", ".join(f"{n}.env" for n in files))


if __name__ == "__main__":
    main()
