# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.3.0] - 2026-12-19

### Added
- Report key: deploy pipelines can authenticate with a long random key instead of an OIDC token. Only its SHA-256 is configured (`CATALOG_REPORT_KEY_SHA256`, several hashes to rotate); the key opens `reportDeployment` and `removeDeployment` and nothing else

## [0.2.0] - 2026-12-18

### Added
- Deployments: where a component runs, `test` or `production`. Deploy pipelines record it with `reportDeployment` / `removeDeployment` (new scope `catalog:report`); agents read it with `getDeployments`, which also says whether the deployed version is the latest
- Cost policy: `getComponent` and `getDeployments` return the `cost` section of the manifest, for the latest and for the deployed version respectively. The section is defined by `necsora-conventions` 0.4.0, which is now the required version
- Production deployment for a single server (`deploy/`: catalog, Postgres, Caddy with automatic HTTPS) and a `release` workflow that publishes the image to ghcr.io on version tags

### Upgrade
- Migration `0003` creates the `deployments` table; it runs at startup unless `CATALOG_MIGRATE_ON_START` is false
- Requires `necsora-conventions` 0.4.0
- New scope `catalog:report` for deploy pipelines: add it to the identity provider if you want pipelines to report deployments

## [0.1.0] - 2026-12-05

### Added
- Indexing of semver releases from GitHub (or a local folder), validated with `necsora-conventions`, stored as immutable snapshots; moved tags re-indexed
- GitHub webhook with HMAC verification, periodic full sync, `syncCatalog` for maintainers
- REST API and MCP tools: `searchComponents`, `getComponent`, `listComponentVersions`, `getManifest`, `getContract`, `findEventProducers`, `findEventConsumers`, `resolveComponents`, `validateApplication`, `draftApplication`, `syncCatalog`
- Backtracking version resolution; application drafting with dependencies, event producers, resource bindings and configuration placeholders
- Events `com.necsora.catalog.version.indexed` and `com.necsora.catalog.version.rejected`
