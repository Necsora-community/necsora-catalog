

<h1 align="center">Necsora Catalog</h1>

<p align="center">
  <b>The app store for <a href="https://necsora.com">Necsora</a> components, built for humans and AI agents.</b><br>
  Discover what exists. Check what fits together. Get a valid <code>application.yaml</code> in minutes.
</p>

<p align="center">
  <img alt="status" src="https://img.shields.io/badge/status-experimental-orange">
  <img alt="version" src="https://img.shields.io/badge/version-0.1-blue">
  <img alt="license" src="https://img.shields.io/badge/license-AGPL--3.0-green">
  <img alt="interfaces" src="https://img.shields.io/badge/interfaces-REST%20%2B%20MCP-purple">
</p>

---

## Why

Building an application out of components raises the same questions again and again:

- 🔎 **What already exists?** Is there a component for identity, notifications, billing?
- 🧩 **Do these versions work together?** `members` needs `identity ^0.1`, but the newest `notifications` needs `identity ^0.2`.
- 📡 **Who publishes this event?** And who is waiting for it?
- ✅ **Is my `application.yaml` complete?** Before you deploy, not after.

The catalog indexes every released version of every component in the Necsora GitHub organization, validates it with the [Necsora conventions](https://github.com/Necsora-community/necsora-conventions), and answers all of the above through a REST API and an [MCP](https://modelcontextprotocol.io) server. An agent can go from "I need user sign-up with welcome emails" to a validated application file without a human reading a single manifest.

> Implements the design specification *Necsora Catalog MCP Server* (milestones M1 to M3).

**Contents:** [Quickstart](#quickstart) · [Use from an agent](#use-from-an-agent-mcp) · [How indexing works](#how-indexing-works) · [Configuration](#configuration) · [Development](#development)

## Quickstart

```bash
docker compose up --build
curl http://localhost:8080/v1/components
curl http://localhost:8080/v1/components/identity
curl http://localhost:8080/v1/events/com.necsora.identity.user.created/producers
```

`docker compose` indexes the example releases in `tests/fixtures/releases`, with Postgres and NATS and **authentication disabled**, for local use only. Interactive API docs: http://localhost:8080/docs

Without Docker: `make install && make dev`.

## Use from an agent (MCP)

```json
{
  "mcpServers": {
    "necsora-catalog": {
      "type": "http",
      "url": "http://localhost:8080/mcp",
      "headers": { "Authorization": "Bearer <token with necsora-catalog:read>" }
    }
  }
}
```

| Tool | REST operation | Purpose |
|---|---|---|
| `searchComponents` | `GET /v1/components` | Find components by text, tag, maturity or provided event |
| `getComponent` | `GET /v1/components/{name}` | What a component does, its operations, events and requirements |
| `listComponentVersions` | `GET /v1/components/{name}/versions` | Versions with status and validation errors |
| `getManifest` | `GET /v1/components/{name}/versions/{version}/manifest` | The `component.yaml` of a version (`latest` accepted) |
| `getContract` | `GET /v1/components/{name}/versions/{version}/contracts/{kind}` | OpenAPI, AsyncAPI or an event schema |
| `findEventProducers` | `GET /v1/events/{event_type}/producers` | Who publishes an event |
| `findEventConsumers` | `GET /v1/events/{event_type}/consumers` | Who consumes it, and whether they require it |
| `getDeployments` | `GET /v1/components/{name}/deployments` | Where a component runs (test, production), which version, and its cost policy |
| `resolveComponents` | `POST /v1/resolutions` | Compatible versions for a set of components, or the conflicts |
| `validateApplication` | `POST /v1/applications/validations` | Check an `application.yaml` against published versions |
| `draftApplication` | `POST /v1/applications/drafts` | Build an `application.yaml` from a list of components |
| `syncCatalog` | `POST /v1/syncs` | Re-index (requires `necsora-catalog:admin`) |

Deploy pipelines (not agents) record where components run with `reportDeployment` (`PUT /v1/components/{name}/deployments/{environment}`, `environment` is `test` or `production`) and `removeDeployment`; both need `necsora-catalog:report`. The catalog stores the latest report per component and environment. Pipelines authenticate with a report key (see [Report key](#report-key)) or with an OIDC token with scope `necsora-catalog:report`.

Query tools are marked read-only for agents, including the three `POST` ones (`x-necsora-read-only`). Every query tool needs `necsora-catalog:read`; `syncCatalog` needs `necsora-catalog:admin`.

### See it in action

> **You:** *I want an app where people sign up and get a welcome email.*
>
> **Agent:**
> 1. `searchComponents` finds `identity` and `notifications`.
> 2. `findEventProducers` on `com.necsora.identity.user.created` confirms `identity` emits the event `notifications` listens to.
> 3. `resolveComponents` picks versions that agree with each other.
> 4. `draftApplication` writes the `application.yaml` and lists the `CHANGE_ME` values to fill in.
> 5. `validateApplication` confirms it is complete.

The same flow as a recipe: `searchComponents` → `getComponent` → `findEventProducers` for the events a component requires → `draftApplication` → fill the `CHANGE_ME` placeholders listed in `todo` → `validateApplication` until `valid` is true.

## How indexing works

```mermaid
flowchart LR
    GH[GitHub release or tag] -->|webhook, periodic sync, syncCatalog| IDX[Indexer]
    IDX -->|read component.yaml at the tag| VAL{Valid?}
    VAL -->|yes| DB[(Postgres: immutable snapshots)]
    VAL -->|no| REJ[(Rejected, kept with errors)]
    DB --> API[REST + MCP]
    IDX -->|version.indexed / version.rejected| BUS{{NATS}}
    API --> U[People and agents]
```

1. A GitHub `release` or tag `create` webhook (HMAC-signed), the periodic sync, or `syncCatalog` names a repository.
2. For each semver tag (`v1.2.3` or `1.2.3`) the indexer reads `component.yaml` at the tag's commit; tags without one are skipped.
3. The manifest is validated with `necsora-conventions` (schema, naming, referenced files), and must match the repository name and the tag version.
4. Valid versions are stored as immutable snapshots: manifest, OpenAPI, AsyncAPI, event schemas, operations and event links. Rejected versions are kept with their errors, hidden from search by default.
5. A tag that moves to another commit is re-indexed and logged.
6. The result is published as `com.necsora.necsora-catalog.version.indexed` or `...version.rejected`.

**Version resolution** is a backtracking search: the newest versions are tried first, and an older one is used only when a newer one makes the set unsatisfiable. Example: `members` (needs `identity ^0.1`) with `notifications` resolves to `notifications 0.1.0`, because `notifications 0.2.0` needs `identity ^0.2`.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `DB_URL` | required | Postgres URL; the catalog uses schema `catalog` |
| `BUS_URL` | unset | Event broker, e.g. `nats://nats:4222`; unset = in-process only |
| `AUTH_MODE`, `OIDC_ISSUER_URL`, `OIDC_AUDIENCE` | `oidc` | Standard authentication settings |
| `NECSORA_CATALOG_SOURCE` | `github` | `github` or `local` |
| `NECSORA_CATALOG_GITHUB_ORG` | — | Organization to index (with `github`) |
| `NECSORA_CATALOG_GITHUB_TOKEN` | — | Fine-grained, read-only token (contents and metadata); optional for public repositories, but strongly recommended for rate limits |
| `NECSORA_CATALOG_GITHUB_API_URL` | `https://api.github.com` | For GitHub Enterprise |
| `NECSORA_CATALOG_LOCAL_PATH` | — | Folder `<repository>/<tag>/<files>` (with `local`) |
| `NECSORA_CATALOG_WEBHOOK_SECRET` | — | Secret of the GitHub webhook; unset disables `/webhooks/github` |
| `NECSORA_CATALOG_REPORT_KEY_SHA256` | — | SHA-256 of the key deploy pipelines send as bearer token to report deployments; comma-separated to rotate; unset disables it |
| `NECSORA_CATALOG_CLERK_PUBLISHABLE_KEY` | — | Clerk publishable key (`pk_...`) of the instance `OIDC_ISSUER_URL` points to; unset disables the account page |
| `NECSORA_CATALOG_PUBLIC_URL` | — | Public origin of the catalog; the account API accepts only sessions issued for it |
| `NECSORA_CATALOG_ADMIN_EMAILS` | — | Comma-separated emails that become active administrators at first sign-in |
| `NECSORA_CATALOG_REQUIRE_APPROVAL` | `true` | New people wait for an administrator to approve them |
| `NECSORA_CATALOG_SIGNING_KEY_FILE`, `NECSORA_CATALOG_SIGNING_KEY_PREVIOUS_FILE` | unset | PEM files (EC P-256) with the key the catalog signs component tokens with, and the previous one while rotating; unset disables token issuing |
| `NECSORA_CATALOG_ACCESS_TOKEN_SECONDS` | `3600` | Lifetime of the tokens signed for components |
| `NECSORA_CATALOG_TOKEN_DEFAULT_DAYS`, `NECSORA_CATALOG_TOKEN_MAX_DAYS` | `90`, `365` | Lifetime of an agent token |
| `NECSORA_CATALOG_SYNC_INTERVAL` | `86400` | Seconds between full syncs; `0` disables them |
| `NECSORA_CATALOG_SYNC_ON_START` | `true` | Full sync at startup |
| `NECSORA_CATALOG_MIGRATE_ON_START` | `true` | Apply migrations at startup |

### Report key

A deploy pipeline reports with a long random key, sent as `Authorization: Bearer <key>`. The key opens only `reportDeployment` and `removeDeployment`: not the queries, not `syncCatalog`. The catalog stores only its hash:

```bash
KEY=$(openssl rand -hex 32)                         # the secret of the pipeline
echo "$KEY" | tr -d '\n' | sha256sum | cut -d' ' -f1  # NECSORA_CATALOG_REPORT_KEY_SHA256, on the server
```

To rotate it, list both hashes separated by a comma, move the pipelines to the new key, then drop the old hash.

### People and agent tokens

Agents read the catalog with a token that belongs to a person. People register and sign in on `/account` (Clerk shows the sign-up form and verifies the email); the catalog keeps its own record of each person (name, email, role, status) and issues tokens from the same page:

1. Someone registers on `/account`. With `NECSORA_CATALOG_REQUIRE_APPROVAL=true` they stay `pending` until an administrator approves them on the same page. The emails in `NECSORA_CATALOG_ADMIN_EMAILS` become active administrators at first sign-in.
2. An active person creates a token for each agent (name, lifetime) and copies it: it is shown once, only its SHA-256 is stored.
3. The agent sends `Authorization: Bearer ncat_...` to the REST API and to `/mcp`. The token is read-only (scope `necsora-catalog:read`), expires, and can be revoked; disabling the person stops all their tokens at once.

4. Each person has a **customer tenant** (`c_...`, shown on the page), assigned at their first sign-in. It is the `tid` of every token issued for them, and what components use to separate customers and to meter usage.

Agents cannot create tokens: `/account/api` accepts only a Clerk session. These routes are not part of the public contract (no OpenAPI, no MCP tools).

### Tokens for the other components

The catalog is also the token issuer of the platform. A person creates the agent token with **read only** or **read and change** access. On the catalog itself it only ever reads. For any other component the agent exchanges it (RFC 8693) for a token signed by the catalog that lasts an hour:

```bash
curl -s https://catalog.example.com/oauth/token \
  -d grant_type=urn:ietf:params:oauth:grant-type:token-exchange \
  -d subject_token=ncat_... -d audience=necsora-identity
# {"access_token": "eyJ...", "token_type": "Bearer", "expires_in": 3600, "scope": "necsora-identity:read"}
```

The signed token carries the person's customer tenant (`tid`), only scopes of that component that the agent token allows (`<component>:read`, and `<component>:admin` for a read-and-change token; ask for fewer with `scope=`) and the agent token as the acting party (`act`). The audience must be a component the person has turned on (see below). Components need no secret and no call to the catalog to verify it: configure them with `OIDC_ISSUER_URL=https://catalog.example.com` and `OIDC_AUDIENCE=<component name>`, and they find the public keys through `/.well-known/openid-configuration`.

Signing key: `python -m catalog.signing > signing-key.pem` (mode 600, never in the repository or the image), then `NECSORA_CATALOG_SIGNING_KEY_FILE=/path/signing-key.pem`. To rotate, generate a new one, point the variable at it and the old one at `NECSORA_CATALOG_SIGNING_KEY_PREVIOUS_FILE`; remove that after `NECSORA_CATALOG_ACCESS_TOKEN_SECONDS`. If the catalog is down nobody gets new tokens, but the ones already issued work until they expire.

Clerk setup (once): in the Clerk dashboard require email verification and the first and last name at sign-up, and add these claims under *Sessions → Customize session token*, because the catalog reads the person's details from the session and never calls Clerk with a secret key:

```json
{ "email": "{{user.primary_email_address}}", "first_name": "{{user.first_name}}", "last_name": "{{user.last_name}}" }
```

### Choosing the modules

On `/account` each person sees every component the catalog lists, with the cost policy its author declared (`cost` in the manifest) and an estimate of the fixed monthly cost of what they turned on. Each module has a switch and a maximum access, **read only** or **read and change**. The token endpoint signs tokens only for modules that are turned on, and never beyond that access: the scope is the intersection of what the agent token allows and what the person chose. Nothing is turned on for a new person. Turning a module off stops new tokens at once; tokens already issued last at most `NECSORA_CATALOG_ACCESS_TOKEN_SECONDS`. Only a person signed in with Clerk can choose: an agent token cannot.

Costs are informative: the catalog charges nothing. An administrator can hide a component from customers (it then cannot be turned on and stops being signed) in the *Module visibility* section of the page.

### Token requests

Every request for a component token made with a valid agent token is kept for `NECSORA_CATALOG_EXCHANGE_RETENTION_DAYS` days (90 by default): when, which agent token, which module, the scope asked and granted and the result, with the reason when it was refused. It shows in the *Token requests* section of `/account`, and each person sees only their own. The agent token and the signed token are never stored. A request made with an unknown, revoked or expired token is refused without leaving a row, because there is nobody to attribute it to. What each module did with the token afterwards is in the module's own call log (`GET /v1/calls`).

### GitHub webhook

In the organization settings, add a webhook to `https://<catalog host>/webhooks/github`, content type `application/json`, the secret of `NECSORA_CATALOG_WEBHOOK_SECRET`, and the events **Releases** and **Branch or tag creation**.

## Roadmap (not built yet)

- **Invoice drafts, prepared automatically.** At the end of each month the platform could prepare, without anyone asking, a draft invoice for each customer (for example Marco) and, from the same data, a statement for each of that customer's gyms. Both come from what is already recorded: the fixed and usage prices declared in each module's manifest (`cost`), the modules the customer turned on, and the usage the modules keep per customer tenant and per application tenant (`usage_hourly`; the gym is the `tenantId` Marco's application chose). Today costs are informative only and nothing is charged.
  - What it needs first: a way for the operator to read every module's usage across customers (modules only show a customer its own), a price list per customer, and a rule to split costs that no tenant owns.
  - Drafts only: a person reviews and approves them. Issuing the legal invoice (numbering, VAT, e-invoicing) stays with the accounting software.
- **Keep the platform up when the catalog is down.** The catalog is a single point of failure: one server, one tunnel, one database. Components fetch its signing keys every 10 minutes and, if it does not answer, refuse every token (401), so a catalog outage stops all of them within about ten minutes; a component restarted during an outage cannot find the keys at all. New agent tokens cannot be issued either, and the ones already issued last an hour.
  - First step: `necsora-core` keeps the last good keys and uses them (up to 24 hours) when the catalog is unreachable, and saves a copy on disk so a restart works too. Then only issuing new tokens depends on the catalog. Components have to be released again with the new core.
  - Then: an external check that alerts when `/ready` fails, and a periodic backup of the catalog database.
  - Only if outages become frequent or others depend on the platform: longer-lived component tokens (slower revocation), and a second instance with a managed database.

### More ideas

Security
- **Agent tokens limited to some application tenants.** Today an agent token works for every application tenant of its customer, so the agent of one gym could read another gym's data. Add an option "only these `tenantId`" when the token is created, copy it into the signed token and have `necsora-core` enforce it. It changes the token contract, so discuss it before building.
- **Immediate revocation.** A revoked token stays valid for up to an hour. Components could check a short list of revoked token ids often.
- **Rate limits and alerts.** Limit `/oauth/token` and calls per customer, and alert on unusual patterns (many refusals in a short time). The call log and the token requests already hold the data.
- **Signing key rotation.** The JWKS can carry several keys, but the procedure and its test are missing.

Product
- **Quotas and spending caps.** Manifests declare `freeQuota` and `maxMonthlyCost`; nothing applies them yet. Modules could warn or refuse when a customer goes over.
- **Operator view.** An endpoint with the usage of every customer, also useful for the invoices above and to alert when a module is down.
- **A second real module** (for example gym bookings), so the template and the conventions are proved on more than `necsora-identity`.

Quality and operations
- **A full check with a real token.** Run the whole chain in production (token exchange, a call to identity, `/v1/calls`, *Token requests*) and look at the *Modules* page in a browser, neither of which has been done yet.
- **End-to-end test in CI** with the catalog and identity started together, so a change to the core cannot break the whole chain unnoticed.
- **Conformance checks in `necsora-validate`:** every module must expose `getUsage` and `listCalls`.
- **Public GHCR packages and signed images**, so images no longer have to be built by hand on the server.

Data and legal duties
- **Export and erase the data of a tenant.** Gyms hold personal data of their members, maybe health data. Every module gets two account-level operations (export everything, delete everything of a `tenantId`) and the catalog can call them on all modules at once. The most urgent one once real customers use the platform.
- **Personal data in the call log.** Paths hold identifiers and rows hold the user. Decide what is erased with a tenant and whether 90 days is too long.

People and permissions
- **Several people per customer.** Today one person is one customer. Marco's staff need the same modules, tokens and costs: invitations and roles (owner, admin, read only) on the customer tenant.
- **Human approval for risky actions.** An agent with "read and change" access could ask permission for destructive operations (for example deleting a user) and wait for a yes, instead of having a free hand.
- **Caps per agent token:** a maximum of calls and of spending per day, so a runaway agent cannot use everything.

Visibility
- **"What did this agent do".** Every module already logs the token that called it. One view on `/account` would join the calls of all modules by token and by day.
- **Status page** with the health of each deployment, which the catalog already knows, and notices when a module changes version or is withdrawn.

For module authors
- **Breaking-change check in CI** on the OpenAPI contract, so a change that breaks agents cannot ship without a major version.
- **SDKs generated from the contract**, using `TokenSource` and the error format.
- **Free test tenants**, to develop without touching real data.

Trust and traceability
- **Log of changes to the account.** Calls and token requests are kept, but not who created or revoked a token, turned a module on or off, or approved or disabled a person. A table of account events, visible to the owner, completes the trail and is cheap to build.
- **Email notices:** a token about to expire, created or revoked, a module turned off, a burst of refused requests. It relies on data already kept.
- **Signing key out of the disk.** The key is a PEM file on the server. A key management service or a hardware module stops whoever gets into the server from signing tokens for anyone.

Where the data lives
- **Hosting in the EU and a recovery plan.** The platform runs on a home server. With real customers, above all with members' data, it needs EU hosting, a data processing agreement and a restore that has been tried, not only a backup.
- **Dedicated instances for a customer** that asks for one (a large gym, a chain), with its own database, while the others stay on the shared one.

Experience of whoever uses the agents
- **Guided first use for a customer:** turn on a first module, create the first agent and try a call with a "try it" button that does the token exchange and shows the result.
- **Events towards the customers' applications.** Modules already publish events (user created, agent revoked). They could be offered to a customer's application as signed webhooks with retries.
- **`/account` in Italian.**

Reliability of modules
- **Idempotency keys on writes,** so an agent that retries after a timeout does not create the same thing twice.
- **Tracing across modules:** the correlation id is in the logs already. Carrying it from one module to the next with OpenTelemetry would let a request be followed along the whole chain.

Later
- **Modules by other developers,** with a review before publishing, versions pinned by the customer and revenue sharing. The catalog already indexes releases, so the road is there, but it changes the kind of product.

## Development

```bash
make install    # dependencies, including dev tools
make test       # 50+ tests: API, composition, indexing, GitHub source (mocked), events, MCP, Schemathesis
make lint
```

Test data lives in `tests/fixtures/releases`: six valid releases of four components, one rejected release, one repository that is not a component.

## License

[GNU AGPL-3.0](LICENSE), with the attribution requirement in [`NOTICE`](NOTICE).
