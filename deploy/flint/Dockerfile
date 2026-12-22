# Flint's chart validator for Neuron (ADR 0019 decision 3): flint-chart-mcp, pinned by the
# lockfile, on Node 22 pinned by the multi-arch index digest (refresh it with
# `docker buildx imagetools inspect node:22-slim`, then rebuild and rerun the pin tests).
#
#   docker build -t neuron-flint:local deploy/flint
#
# The sidecar reads no files (--disable-file-reference), serves the Vega-Lite backend only (the
# pin in src/neuron_agent/tools/flint.py is for that definition), and answers only the Host
# names compose gives it. It holds no secret; compose puts it on a network with no route out.
FROM node:22-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e

WORKDIR /srv/flint
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts && npm cache clean --force

USER node
ENV NODE_ENV=production
EXPOSE 8090
CMD ["node", "node_modules/flint-chart-mcp/dist/cli.js", \
     "--transport", "http", "--host", "0.0.0.0", "--port", "8090", \
     "--disable-file-reference", "--backends", "vegalite", \
     "--allowed-hosts", "flint,flint:8090"]
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:8090/mcp').then(r=>process.exit(r.status<500?0:1),()=>process.exit(1))"]
