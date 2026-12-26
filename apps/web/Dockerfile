# syntax=docker/dockerfile:1
# The web app and the server that delivers it (ADR-034). Build it from the root of the repository:
#
#   docker build -f apps/web/Dockerfile -t research-web .
#
# A build of the app that is already there can be used instead of the first two stages:
#
#   pnpm --filter @research/web build:server
#   docker build -f apps/web/Dockerfile --build-context site=apps/web/dist -t research-web .
#
# Base images are pinned by digest; Dependabot proposes new ones.
FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS build

WORKDIR /src
RUN corepack enable

# Dependencies first, so code changes do not invalidate this layer.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json apps/web/
COPY packages/api-client/package.json packages/api-client/
COPY packages/contracts/package.json packages/contracts/
COPY packages/scene/package.json packages/scene/
COPY packages/state/package.json packages/state/
COPY packages/ui/package.json packages/ui/
RUN pnpm install --frozen-lockfile --filter "@research/web..."

COPY tsconfig.base.json ./
COPY packages packages
COPY apps/web apps/web
RUN pnpm --filter @research/web build:server

FROM scratch AS site
COPY --from=build /src/apps/web/dist /

# Caddy with current versions of Go and of its libraries (server/main.go).
FROM golang:1.27.5-alpine@sha256:8a75a689dd0c842764e6df05ff6d8a06fd2c2824f3668352f747bef28e6b39fa AS server

WORKDIR /src
RUN apk add --no-cache mailcap
COPY apps/web/server/go.mod apps/web/server/go.sum ./
RUN go mod download
COPY apps/web/server/main.go ./
RUN CGO_ENABLED=0 go build -trimpath -ldflags "-s -w" -o /web-server .

# Nothing but the server and the app: no shell and no library that would need updates.
FROM scratch
COPY --from=server /web-server /usr/bin/web-server
# What each kind of file is, and whose certificates to believe if the API is behind TLS.
COPY --from=server /etc/mime.types /etc/mime.types
COPY --from=server /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt

COPY apps/web/Caddyfile /etc/caddy/Caddyfile
COPY --from=site / /srv

# Where the server notes when it last tidied up its (unused) store of certificates.
ENV XDG_DATA_HOME=/tmp XDG_CONFIG_HOME=/tmp
USER 10001
EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD ["/usr/bin/web-server", "healthcheck"]

CMD ["/usr/bin/web-server", "run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
