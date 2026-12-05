# catalog

Catalog of Necsora components: discover, inspect and compose them through REST and MCP

> Status: `experimental` (v0.1). A [Necsora](https://necsora.com) component, generated from [component-template](https://github.com/necsora/component-template).

## Quickstart

```bash
docker compose up --build
curl http://localhost:8080/health
curl -X POST http://localhost:8080/v1/items -H 'Content-Type: application/json' -d '{"name": "First"}'
curl http://localhost:8080/v1/items
```

`docker compose` starts the component with Postgres and NATS, with **authentication disabled** (`AUTH_MODE=none`), for local use only. Interactive API docs: http://localhost:8080/docs

Without Docker:

```bash
make install
make dev        # SQLite file, auth disabled, auto-reload
```

## API

The contract is [`api/openapi.yaml`](api/openapi.yaml) and is the source of truth: the test suite fails if the implementation diverges from it.

| Method | Path | Scope |
|---|---|---|
| `GET` | `/v1/items` | `catalog:read` |
| `POST` | `/v1/items` | `catalog:write` |
| `GET` | `/v1/items/{item_id}` | `catalog:read` |
| `DELETE` | `/v1/items/{item_id}` | `catalog:write` |

Errors follow Problem Details (RFC 9457). The component is **single-tenant**.

## Events

Published as CloudEvents through a transactional outbox (an event exists if and only if the change was committed) and relayed to the broker:

| Type | Data schema |
|---|---|
| `com.necsora.catalog.item.created` | [`events/item.created.json`](events/item.created.json) |
| `com.necsora.catalog.item.deleted` | [`events/item.deleted.json`](events/item.deleted.json) |

Full description in [`events/asyncapi.yaml`](events/asyncapi.yaml). To consume events from other components, add handlers in `src/catalog/handlers.py`: each runs at most once per event, in a transaction.

## Use from an agent (MCP)

The component is also an MCP server at `/mcp` (Streamable HTTP). Every API operation is a tool with the same name as its `operationId` (`listItems`, `createItem`, …), with the same token, scopes, tenant isolation and errors as the API.

```json
{
  "mcpServers": {
    "catalog": {
      "type": "http",
      "url": "http://localhost:8080/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

## Configuration

| Variable | Required | Description |
|---|---|---|
| `DB_URL` | yes | Postgres URL; the component uses its own schema `catalog` |
| `BUS_URL` | in production | Event broker, e.g. `nats://nats:4222`; unset = in-process only |
| `AUTH_MODE` | no | `oidc` (default) or `none` for local development |
| `OIDC_ISSUER_URL` | with `oidc` | Token issuer |
| `OIDC_AUDIENCE` | with `oidc` | Expected audience |
| `LOG_LEVEL` | no | `debug`, `info` (default), `warn`, `error` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | no | Enables tracing (install the `otel` extra) |
| `CATALOG_MIGRATE_ON_START` | no | Apply migrations at startup (default `true`) |

## Development

```bash
make install    # dependencies, including dev tools
make test       # unit, events, MCP and Schemathesis contract tests (no external services)
make lint       # ruff check + format check
make format     # apply formatting
```

New database migration:

```bash
DB_URL=postgresql://... alembic revision -m "add something"
```

### Spec-driven development (GitHub Spec Kit + TDD)

```bash
make spec-init            # AI=claude by default; e.g. make spec-init AI=copilot
```

It installs [Spec Kit](https://github.com/github/spec-kit) and the community [TDD extension](https://github.com/d0whc3r/spec-kit-tdd) (Spec Kit asks for confirmation before installing it). Then, in your coding agent (Claude Code syntax; other agents use dots, e.g. `/speckit.specify`):

Once per repository:

1. `/speckit-constitution`: project principles; ask it to follow the [Necsora conventions](https://github.com/necsora/conventions) (contract first, events through the outbox, scopes, tenant from the token)
2. `/speckit-tdd-setup`: detects the test stack (`make test`, `make lint`) and records it

For each feature:

1. `/speckit-specify`: what and why, no technology
2. `/speckit-plan`: how, on this stack (FastAPI on necsora-core, `api/openapi.yaml` first, events in `events/`)
3. `/speckit-tasks`
4. `/speckit-tdd-plan`: turns acceptance criteria into a test list and makes test tasks mandatory
5. `/speckit-tdd-run`: red-green-refactor, one behavior at a time
6. `/speckit-implement`: only the remaining non-behavioral work
7. `/speckit-tdd-verify`, then `/speckit-converge` until it reports `Converged`

The test suite (contract tests, Schemathesis, manifest checks) catches any drift between the generated code and the component contract.

### Where to start

1. Describe your resources in `api/openapi.yaml` and your events in `events/`
2. Replace the `items` example in `models.py`, `api/items.py`, the migrations and the tests
3. Update `component.yaml` (description, events, scopes, `agent.summary`)

## Use in a Necsora application

```yaml
components:
  - name: catalog
    version: ^0.1
```

## Keeping up with the template

```bash
copier update
```

## License

[GNU AGPL-3.0](LICENSE), with the attribution requirement in [`NOTICE`](NOTICE).
