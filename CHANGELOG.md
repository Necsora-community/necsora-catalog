# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-05

### Added
- Indexing of semver releases from GitHub (or a local folder), validated with `necsora-conventions`, stored as immutable snapshots; moved tags re-indexed
- GitHub webhook with HMAC verification, periodic full sync, `syncCatalog` for maintainers
- REST API and MCP tools: `searchComponents`, `getComponent`, `listComponentVersions`, `getManifest`, `getContract`, `findEventProducers`, `findEventConsumers`, `resolveComponents`, `validateApplication`, `draftApplication`, `syncCatalog`
- Backtracking version resolution; application drafting with dependencies, event producers, resource bindings and configuration placeholders
- Events `com.necsora.catalog.version.indexed` and `com.necsora.catalog.version.rejected`
