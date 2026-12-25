# Stockflow frontend

Web interface of Stockflow: build system dynamics models on a diagram or as text, see changes live,
run analyses in the background, and replay and explain the results on the diagram.

Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4, React Flow, ECharts, CodeMirror, KaTeX.

## Run it

Requires Node 22 and the Stockflow backend on `http://localhost:8000`.

```bash
npm ci
npm run dev                 # http://localhost:3000
```

Without the backend, start the mock API first. It serves small models, one of them with modules,
agents and a process, one with a map and a rule, a story, and follows `../backend/docs/api.md`:

```bash
npm run mock                # http://localhost:8000
```

## Commands

| Command | Purpose |
|---|---|
| `npm run dev` | Development server |
| `npm run build` | Production build in `.next/standalone` |
| `npm start` | Serve the production build |
| `npm run lint` / `typecheck` / `test` | ESLint, TypeScript, Vitest |
| `npm run mock` | Mock API (`PORT`, default 8000; `MOCK_TICK`, ms between progress steps) |

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `BACKEND_URL` | `http://localhost:8000` | API address as seen from the Next.js server, read at run time |
| `PORT`, `HOSTNAME` | `3000`, `0.0.0.0` | Listening address of the production server |

The browser only talks to this service. `/api/v1/*` is streamed to `BACKEND_URL`, so one image
works in every environment and the backend needs no CORS setup.

## Docker

```bash
docker compose up --build                                  # backend on the host, port 8000
BACKEND_URL=http://api.internal:8000 docker compose up     # backend elsewhere
```

The first command suits Docker Desktop. On Linux without it, a container cannot reach a service that listens on
`127.0.0.1` of the host, as the API does. If the API runs from its own Compose file, join its network:

```bash
BACKEND_URL=http://backend:8000 docker compose up --build -d
docker network connect stockflow-backend_default stockflow-frontend-frontend-1
```

`GET /healthz` reports whether this service is alive. The backend has its own health endpoint.

## Notes on versions

- TypeScript stays on 6.0: `typescript-eslint` (used by `eslint-config-next`) supports versions
  below 6.1.
- `yaml` is a development dependency: only the mock server uses it, to read and patch models.
- ESLint stays on 9: `eslint-plugin-react`, also used by that configuration, supports up to 9.7.

More: [architecture](docs/architecture.md), [UI guide](docs/ui-guide.md).
