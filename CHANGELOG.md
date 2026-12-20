# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.8.1] - 2026-12-20

### Fixed
- The deletion of old token requests did not run during the first hour after the machine started (the timer compared against the uptime). It now runs on the first request. 0.8.0 has no other change.

## [0.8.0] - 2026-12-20

### Added
- **Token requests**: every request for a component token made with a valid agent token is kept (table `token_exchanges`, migration `0007`): when, which agent token, which module, the scope asked and granted, and the result, with the reason when it was refused. Never the agent token or the signed token. Requests with an unknown, revoked or expired token leave no row, so nobody can fill the table. Rows are deleted after `NECSORA_CATALOG_EXCHANGE_RETENTION_DAYS` (90 by default)
- *Token requests* section on `/account` and `GET /account/api/exchanges` (session only; filters `outcome`, paging by `limit` and `cursor`): each person sees only the requests of their own customer tenant

## [0.7.0] - 2026-12-20

People choose which components their agents may use.

### Added
- **Modules** section on `/account`: every listed component with its cost policy, a switch and a maximum access (read, or read and change), and an estimate of the fixed monthly cost of what is turned on. API (session only, never agent tokens): `GET /account/api/modules`, `PUT` and `DELETE /account/api/modules/{name}`.
- **Visibility**: an administrator can hide a component (`PUT /account/api/admin/modules/{name}/listing`). A hidden component is not offered, cannot be turned on and is no longer signed.
- Migration 0006: `customer_modules` table and `components.listed`.

### Changed
- `POST /oauth/token` signs tokens only for components the customer has turned on (`invalid_target`, 403 otherwise). The scope is capped by the access the customer chose for that component.
- Upgrade: customers who already exist get, with migration 0006, every component that is deployed somewhere, with full access, so nothing they use stops working. New customers start with nothing turned on.

## [0.6.0] - 2026-12-20

The catalog becomes the token issuer of the platform: people still sign up and sign in with Clerk, and agents use their catalog token to get short-lived tokens for the other components.

### Added
- **Customer tenant**: every person gets an opaque `customerId` (`c_...`) at their first sign-in; existing users get one with migration 0005. It is the `tid` of the tokens issued for them
- **Token exchange** (`POST /oauth/token`, RFC 8693): an agent token (`ncat_...`) is swapped for a token signed by the catalog, valid for one component and one hour, carrying `tid`, the allowed scopes and the agent token as `act`
- OIDC discovery (`/.well-known/openid-configuration`) and public keys (`/.well-known/jwks.json`, ES256), so components verify these tokens like any other OIDC token, with no secret and no call to the catalog
- Agent tokens have an access level: `read` (default) or `admin` (may ask for the component's `:admin` scope). On the catalog itself they still only read
- Signing keys: `NECSORA_CATALOG_SIGNING_KEY_FILE`, `NECSORA_CATALOG_SIGNING_KEY_PREVIOUS_FILE` (rotation), `NECSORA_CATALOG_ACCESS_TOKEN_SECONDS`, and `python -m catalog.signing` to generate a key. Without a key, issuing is off
- The account page shows the customer tenant and lets you pick the access level

### Changed
- Uses `necsora-core` 0.4.0 (`Principal.customer_id`) and `necsora-conventions` 0.5.0

### Upgrade
- Migration 0005 adds `users.customer_id` and `user_tokens.access` (existing tokens stay `read`)
- To enable issuing, generate a key file, mount it read-only and set `NECSORA_CATALOG_SIGNING_KEY_FILE`

## [0.5.3] - 2026-12-19

### Fixed
- The account page now hands the `@clerk/ui` bundle to Clerk when it loads (`Clerk.load({ ui })`), as Clerk 6 requires: loading the bundle alone was not enough and the forms still did not open. Checked in a browser against a real Clerk instance

## [0.5.2] - 2026-12-19

### Fixed
- With Clerk's browser SDK 6 the sign-up and sign-in forms live in a separate bundle (`@clerk/ui`), which the account page did not load: the Register and Sign in buttons did nothing. It loads the bundle now

## [0.5.1] - 2026-12-19

### Fixed
- The account page loaded Clerk's browser SDK 5, which Clerk now refuses ("this app uses an obsolete version of Clerk"), so nobody could register. It loads version 6 (Core 3)

## [0.5.0] - 2026-12-19

### Added
- People and agent tokens. A person registers and signs in on `/account` (Clerk handles the form and the email verification); the catalog stores them in the new `users` table and, once an administrator has approved them, lets them create read-only tokens (`ncat_...`) for their agents. Tokens expire (90 days by default, 365 at most), can be revoked, and stop working when the person is disabled. They are accepted by the REST API and by `/mcp`, and only for reading
- Administrators approve or disable people on the same page. Emails in `NECSORA_CATALOG_ADMIN_EMAILS` become administrators at first sign-in
- New settings: `NECSORA_CATALOG_CLERK_PUBLISHABLE_KEY`, `NECSORA_CATALOG_PUBLIC_URL`, `NECSORA_CATALOG_ADMIN_EMAILS`, `NECSORA_CATALOG_REQUIRE_APPROVAL`, `NECSORA_CATALOG_TOKEN_DEFAULT_DAYS`, `NECSORA_CATALOG_TOKEN_MAX_DAYS`

### Upgrade
- Migration `0004` adds the `users` and `user_tokens` tables; it runs at startup
- Nothing changes until `NECSORA_CATALOG_CLERK_PUBLISHABLE_KEY` is set. See "People and agent tokens" in the README for the one-time Clerk setup

## [0.4.0] - 2026-12-19

### Changed
- **Breaking:** `metadata.name` is now `necsora-catalog`, as the conventions require it to match the repository. The catalog was rejected by its own indexer until now. Everything the conventions derive from the name changes with it:
  - events: `com.necsora.catalog.version.indexed` and `.rejected` become `com.necsora.necsora-catalog.version.indexed` and `.rejected` (the CloudEvents `source` is `/necsora-catalog`)
  - scopes: `catalog:read`, `catalog:admin` and `catalog:report` become `necsora-catalog:read`, `necsora-catalog:admin` and `necsora-catalog:report`
  - configuration: `CATALOG_SOURCE`, `CATALOG_GITHUB_ORG`, `CATALOG_GITHUB_TOKEN`, `CATALOG_GITHUB_API_URL`, `CATALOG_LOCAL_PATH`, `CATALOG_WEBHOOK_SECRET`, `CATALOG_REPORT_KEY_SHA256`, `CATALOG_SYNC_INTERVAL`, `CATALOG_SYNC_ON_START` and `CATALOG_MIGRATE_ON_START` get the prefix `NECSORA_CATALOG_` instead of `CATALOG_`
  - the default OIDC audience is `necsora-catalog`

### Upgrade
- Rename the variables in your `.env` as above; the old names are ignored. The deployment-only variables of `deploy/` (`CATALOG_VERSION`, `CATALOG_DOMAIN`, `CATALOG_BIND`, `CATALOG_PORT`) keep their names
- Identity provider: issue tokens with the new scope names and the audience `necsora-catalog`
- Report keys keep working; the database needs no migration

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
