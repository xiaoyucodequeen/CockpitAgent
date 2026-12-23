# Configuration

Copy root `.env.example` to `.env` and supply your own values. The backend,
control Agent, calibration entry point, and Vite read the root environment file.
Existing process environment variables take precedence. Never place an API key
in a `VITE_` variable: these variables are exposed in the browser bundle.

The example leaves every model API key blank. `MODEL_API_KEY` and `DATABASE_URL`
are required by the backend. Model/robot addresses are examples, not distributed
services. The official base UI-TARS model is not the omitted fine-tuned model.

## Local HTTP

Use the defaults: backend port 8081, `WEBSOCKET_URL=ws://localhost:8081/ws`,
`VITE_BACKEND_SCHEME=http`, and frontend port 5173. Leave SSL variables unset.

## Optional TLS

Generate your own trusted certificates. Set `SSL_KEYFILE` and `SSL_CERTFILE` to
absolute paths for the backend, `WEBSOCKET_URL=wss://HOST:8081/ws`, and
`VITE_BACKEND_SCHEME=https`/`VITE_BACKEND_HOST=HOST` for the browser. For a TLS Vite
server set both `VITE_SSL_KEY_PATH` and `VITE_SSL_CERT_PATH` (paths relative to
`cockpitagent/frontend/`, or absolute). If enabling ASR, use a matching ASR WebSocket scheme.
Restart the processes after changing environment variables.

## Optional resource paths

- `CONTEXT_FILE`, `CONTEXT_TEXT_FILE`, `ELEMENTS_TEXT_FILE`: locally supplied legacy
  context resources; the default location is `cockpitagent/backend/resources/`.
- `UOG_DOCK_ICONS_PATH`: optional local dock template; omitted from this artifact.
- `PARKING_ASSET_DIR`: your validated parking manifest/templates directory.

Missing legacy context or parking data gives a resource-preparation error rather
than supplying the original vehicle data. Full navigation requires a populated UOG
and reference images; an empty database is not a replacement for these resources.
