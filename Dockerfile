# Both bases are pinned by digest (the multi-arch index digest); the tag stays in the FROM line
# and in the comment so Dependabot can bump tag and digest together.
# ghcr.io/astral-sh/uv:0.13.13-python3.13-trixie-slim
FROM ghcr.io/astral-sh/uv:0.13.15-python3.13-trixie-slim@sha256:38698d254ca91aa02369aafb0d5eddad6b1a0efae58c9cbd692b2668a7f5ea24 AS builder
# UV_COMPILE_BYTECODE: the runtime cannot write bytecode (PYTHONDONTWRITEBYTECODE, a read-only
# venv), so it is compiled here once instead of on every start of every process.
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=120 \
    UV_COMPILE_BYTECODE=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
# README.md, LICENSE and NOTICE are named by pyproject.toml (readme, license-files), so the
# package build needs them; nothing else outside src/ is built.
COPY README.md LICENSE NOTICE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# python:3.13-slim-trixie
FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
# Build arguments are recorded by provenance: labels only, never a secret.
ARG GIT_SHA=unknown
ARG VERSION=1.4.0
LABEL org.opencontainers.image.source="https://github.com/Md-Nisar/neuron" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.version="${VERSION}"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000
WORKDIR /app
# The newest base digest already carries the apt fix but not these Debian security updates, and
# Trivy fails image-publish and image-rescan on them: zlib1g (1:1.3.dfsg+really1.3.1-1+deb13u1),
# libzstd1 (1.5.7+dfsg-1+deb13u1, CVE-2026-124851), OpenSSL's libssl3t64, openssl and
# openssl-provider-legacy (3.5.10-1~deb13u1, CVE-2026-107494 and CVE-2026-124709) and glibc's
# libc6 and libc-bin (2.41-12+deb13u6, CVE-2026-136270), #676, and shadow's login and passwd
# (1:4.17.5-0+deb13u1, CVE-2026-150246).
# Upgrade only those packages; remove each once the base digest ships its fixed version.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends --only-upgrade \
        libc-bin libc6 libssl3t64 libzstd1 login openssl openssl-provider-legacy passwd zlib1g \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser
COPY --from=builder /app/.venv /app/.venv
# The app runs from /app/.venv, which has no pip. The base image's own pip and setuptools
# (and the packages pip vendors) only add scanner findings and an install tool to a runtime
# image, so they are removed from the base interpreter, not the venv's (PATH starts with
# /app/.venv/bin, so the base one is addressed by path). #140: the first scan on main flagged them.
# The same layer makes the local blob store's directory (APP_KNOWLEDGE_BLOB_ROOT, development
# only): a volume mounted there takes this owner, so the API and the worker can use uploaded files.
RUN /usr/local/bin/python -m pip uninstall --yes pip setuptools wheel \
    && rm -rf /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13 \
    && ! /usr/local/bin/python -c "import pip" 2>/dev/null \
    && mkdir -p /var/lib/neuron/knowledge-blobs \
    && chown 10001:10001 /var/lib/neuron/knowledge-blobs
USER 10001:10001
EXPOSE 8000
# A bare interpreter: loading the settings every 30 seconds costs more than the probe itself.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health/live' % os.environ.get('APP_PORT', '8000'), timeout=2).read()"
CMD ["neuron-api"]
