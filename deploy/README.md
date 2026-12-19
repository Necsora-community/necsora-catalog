# Deploying the catalog on your own server

One server with Docker and Docker Compose: the catalog, Postgres and Caddy, which obtains the HTTPS certificate by itself.

## Before you start

1. A DNS record (e.g. `catalog.example.org`) pointing to the server, and ports 80 and 443 open.
2. The image published: push a tag `vX.Y.Z` and the `release` workflow publishes `ghcr.io/necsora-community/necsora-catalog:X.Y.Z`. If the package is private, run `docker login ghcr.io` on the server with a token that has `read:packages`.
3. An OIDC provider (the catalog does not start without `OIDC_ISSUER_URL`; there is deliberately no way to expose it with authentication off).
4. A fine-grained GitHub token, read-only on contents and metadata of the organization.

## Install

```bash
git clone https://github.com/Necsora-community/necsora-catalog.git && cd necsora-catalog/deploy
cp .env.example .env && chmod 600 .env     # fill in the values
docker compose pull
docker compose up -d
curl https://<CATALOG_DOMAIN>/health
```

The first start applies the database migrations and indexes the organization.

## Pipeline key

Pipelines report where each component runs with a key that opens only the two deployment write endpoints.

```bash
KEY=$(openssl rand -hex 32)                              # keep it: it is the pipeline secret
echo "$KEY" | tr -d '\n' | sha256sum | cut -d' ' -f1       # put this hash in NECSORA_CATALOG_REPORT_KEY_SHA256
```

Store `$KEY` as the secret `CATALOG_REPORT_KEY` of the component repositories (or of the organization) and call the `report-deployment` workflow with `catalog-token: ${{ secrets.CATALOG_REPORT_KEY }}`. To rotate, set both hashes separated by a comma, move the pipelines to the new key, then remove the old hash and restart.

## Behind a Cloudflare Tunnel

If the server already exposes services through a tunnel (and something else uses ports 80/443), use `docker-compose.tunnel.yaml`: catalog and Postgres only, with the catalog published on `CATALOG_BIND:CATALOG_PORT` (default `127.0.0.1:8081`). Point a public hostname of the tunnel to `http://<CATALOG_BIND>:<CATALOG_PORT>`; Cloudflare provides the HTTPS certificate. `CATALOG_DOMAIN` is not needed.

```bash
docker compose -f docker-compose.tunnel.yaml up -d
curl http://<CATALOG_BIND>:<CATALOG_PORT>/health
```

## GitHub webhook

In the organization settings add a webhook to `https://<CATALOG_DOMAIN>/webhooks/github`, content type `application/json`, the secret of `NECSORA_CATALOG_WEBHOOK_SECRET`, events **Releases** and **Branch or tag creation**. Without it the catalog only syncs once a day (`NECSORA_CATALOG_SYNC_INTERVAL`).

## Update

```bash
# set CATALOG_VERSION in .env, then:
docker compose pull && docker compose up -d
```

## Backup

The only state is the Postgres volume, and it can be rebuilt from GitHub except for the deployments reported by the pipelines.

```bash
docker compose exec -T db pg_dump -U catalog catalog | gzip > catalog-$(date +%F).sql.gz
```

Run it from cron and copy the file off the server.

## Events

`BUS_URL` is not set: events (`version.indexed`, `version.rejected`) stay in the process. When something needs to consume them, add a NATS service and set `BUS_URL=nats://nats:4222`.
