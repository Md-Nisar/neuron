# Keycloak with Neuron's login theme, for the local stack (`docker compose up`). The theme JAR
# is built here, so the host needs neither Node, Maven nor a JDK.
# node:22.22.0-bookworm-slim
FROM node:26.13.1-bookworm-slim@sha256:0042e17d232a87a2cd485be1da7900fca4d10a4ad11b29e9285da1d2e54798c9 AS node

# keycloakify packages the theme with Maven, so the build runs on a Maven and JDK image with
# Node copied in (no package install).
# maven:3.9.16-eclipse-temurin-21
FROM maven:3.10.0-eclipse-temurin-27@sha256:a83dca2f65c72ace081f55a63231adbd6d88741caa4fdc68f7d5c9e450d1070c AS build
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
WORKDIR /theme
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY . .
RUN npm run build-keycloak-theme

# quay.io/keycloak/keycloak:26.8.2-2
FROM quay.io/keycloak/keycloak:26.8.2-3@sha256:7e66a96e4739239070aeaf72e4c5decf0f7f682cfc725b9f7ea2b336eaba38b3
COPY --from=build /theme/dist_keycloak/neuron-theme.jar /opt/keycloak/providers/
USER 1000
