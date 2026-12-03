# ProjectFlow → QM Agent

The QM Agent navigation entry is disabled unless ProjectFlow receives a valid `WORKSPACE_MANAGER_QM_AUTHORIZED_URL`. It opens QM directly in a new tab; ProjectFlow never proxies QM requests, login cookies, tokens, streaming, or WebSocket/SSE connections. Its status page checks only `127.0.0.1:28082/healthz` and exposes a boolean result. It is served only in self-hosted mode (`AUTH_MODE=none`); under `AUTH_MODE=required` the link, page and status API return 404 for everyone, because hosted mode has no instance-operator role. The probe result is cached for 5 seconds. In `AUTH_MODE=none` the page is only as private as ProjectFlow itself, so QM's own origin must enforce Access and QM sign-in.

## Dell state checked 2026-12-02

- QM v0.1.20 answers HTTP 200 at both `127.0.0.1:28080/healthz` and `127.0.0.1:28082/healthz`; both ports listen only on loopback.
- The installed Cloudflare tunnel routes `workspace.mesflow.net` to ProjectFlow at `127.0.0.1:8765`. No dedicated QM hostname/route was found. That existing route must not be repointed.
- The QM deployment config currently sets `publicUrl` to `http://localhost:28082`. A remote URL would therefore be unsafe/inconsistent until QM configuration and its auth callbacks are aligned.
- No remote QM auth, cookie, SSE, WebSocket, forwarded Host/proto, or agent-reply acceptance has been run. No public URL is configured in this ProjectFlow feature.

## Enable only after an admin provisions private access

1. Select a dedicated hostname (for example `qm.mesflow.net`) that the owner controls.
2. Add a Cloudflare Tunnel ingress for that hostname to `http://127.0.0.1:28082`, with the existing catch-all deny behavior retained. Add a Cloudflare Access application that permits only the intended identity or group. Do not route port 28080 and do not make an unauthenticated/public bypass.
3. In the pinned QM deployment directory, change the QM `publicUrl` to the exact `https://<dedicated-hostname>` origin, then use the pinned CLI's `check`, `doctor`, and `up` workflow. QM's official deployment contract derives public service URLs from `publicUrl`; the built-in broker derives its issuer and `/auth/callback` from that origin. For an external OIDC provider, register the exact `https://<dedicated-hostname>/auth/callback`. Keep QM's own user allow-list/login enabled.
4. Configure `WORKSPACE_MANAGER_QM_AUTHORIZED_URL=https://<dedicated-hostname>` in the ProjectFlow service environment and restart only the intended dev/test ProjectFlow instance. The link remains absent when unset or invalid.
5. Verify from an authorized remote Mac/iPhone browser: unauthenticated gateway denial/login, successful Access and QM login, callback host/scheme, UI assets, streaming/WebSocket/SSE, and only then a harmless agent reply. This requires a model provider already authorized for QM; do not spend API credits for a link check.

## Rollback

Unset `WORKSPACE_MANAGER_QM_AUTHORIZED_URL` and restart the dev/test ProjectFlow instance; the entry disappears. To roll back remote access, disable the dedicated Access application/ingress. Keep QM's ports bound to loopback; do not run `qm down --purge` or delete volumes for this UI rollback.

Pinned QM v0.1.20 references: [Docker target and `publicUrl`](https://github.com/yc-software/qm/blob/ff2f9054af2c72d5f391960db9346dc6bf683f63/cli/README.md#docker); [OIDC issuer and callback derivation](https://github.com/yc-software/qm/blob/ff2f9054af2c72d5f391960db9346dc6bf683f63/cli/src/services.ts#L932-L954).
