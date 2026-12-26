# Keycloak with Neuron's login theme, for the local stack (`docker compose up`). The theme JAR
# is built here, so the host needs neither Node, Maven nor a JDK.
# node:22.22.0-bookworm-slim
FROM node:26.15.0-bookworm-slim@sha256:4a5807762790d6e489c993634938788d597859e636be4c5219f4f3690119ba2f AS node

# keycloakify packages the theme with Maven, so the build runs on a Maven and JDK image with
# Node copied in (no package install).
# maven:3.9.16-eclipse-temurin-21
FROM maven:3.10.2-eclipse-temurin-27@sha256:f290c21ed5f807f94c4d9cb4bfd7d73fa2be3b3905ee508130352935eea0e23f AS build
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
# Maven Central answers 429 when GitHub's runners fetch too much; Maven's default of 3 retries
# (5, 10, 15 s) gave up in CI. 10 retries wait up to about 4.5 minutes. keycloakify passes
# MAVEN_OPTS on to its `mvn` call.
ENV MAVEN_OPTS="-Daether.connector.http.retryHandler.count=10"
WORKDIR /theme
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts
COPY . .
RUN npm run build-keycloak-theme

# quay.io/keycloak/keycloak:26.8.2-3
FROM quay.io/keycloak/keycloak:26.8.4-2@sha256:d6fa62cdbf02f731d58ecc23d26dc90d3696a7bd839d6452189ad19b454bb165
COPY --from=build /theme/dist_keycloak/neuron-theme.jar /opt/keycloak/providers/
USER 1000
