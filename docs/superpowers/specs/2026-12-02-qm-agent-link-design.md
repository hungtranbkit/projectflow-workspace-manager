# QM Agent Link Design

## Intent and scope

Give ProjectFlow users a mobile-friendly QM Agent entry that opens QM directly on its own HTTPS origin. Show local QM health only after an operator configures an authorized QM origin. The entry remains disabled by default. This change does not create or alter a tunnel, proxy, DNS record, Cloudflare Access policy, QM auth setting, or production deployment.

## Approaches

- **Dedicated HTTPS origin and new tab (selected):** preserves QM routing, cookies, streaming/WebSocket/SSE, and OIDC redirects. Requires the operator's gateway route and QM `publicUrl` to agree.
- **Subpath on ProjectFlow:** rejected unless QM explicitly supports it; its docs derive callbacks and URLs from one `publicUrl`, and no compatible subpath proxy exists.
- **Generic reverse proxy:** rejected because it adds credential and streaming boundaries and risks bypassing gateway/QM authentication.

## Behavior and constraints

- `WORKSPACE_MANAGER_QM_AUTHORIZED_URL` is an operator-supplied HTTPS origin. Invalid URLs fail closed; only a public DNS hostname at the origin root is accepted.
- With no valid URL, the QM Agent navigation item and page are absent and status returns 404.
- With a valid URL, the page offers a `noopener noreferrer` link to the exact origin and reports only whether `http://127.0.0.1:28082/healthz` returns HTTP 200. Health checks never follow redirects or return upstream bodies.
- Under ProjectFlow `AUTH_MODE=required`, the page redirects anonymous users to login and status returns 401. No QM credential or cookie is copied into ProjectFlow.
- The QM gateway must enforce private access. Before remote login, QM `publicUrl` and generated OIDC endpoints/callbacks must use the same HTTPS origin; preserve QM's own login checks. Both QM host ports remain loopback-only.

## Acceptance

Tests cover invalid-origin rejection, hidden/unavailable state without config, healthy/unhealthy reporting, exact safe external link, and auth rejection. Browser QA verifies the ProjectFlow page and separate-origin link; gateway streaming/auth acceptance remains blocked until the operator configures the dedicated route and matching QM public URL.
