# ProjectFlow Workspace Manager — project context

## Snapshot

- Repository: `hungtranbkit/projectflow-workspace-manager`; QM Agent integration is isolated in branch `agent/codex/qm-agent-link` at `/home/dell/workspace/.worktrees/projectflow-qm-agent-link`.
- Implementation commit: `812f0f1b6d606a8e92fc154f865c3ac1054b5780`; PR #123 is open against `main`, not merged or deployed.
- Canonical specifications live under `specs/`; feature changes require a FeatureSpec and traceable Task linkage per `AGENTS.md`.
- ProjectFlow listens on loopback port 8765. An installed Cloudflare config maps `workspace.mesflow.net` to it; no dedicated QM hostname/access route was found.
- QM v0.1.20 responds HTTP 200 on Dell loopback ports 28080 and 28082. Both listeners are `127.0.0.1`.
- QM's current `publicUrl` is `http://localhost:28082`; remote login is not ready. Official QM docs derive portal/OIDC callback URLs from `publicUrl`; do not claim remote readiness until gateway origin, access policy, QM `publicUrl`, and callback match.

## Current handoff

- Building an opt-in ProjectFlow menu/page and loopback health status only; no gateway, QM config, credentials, or production service changes.
- No `PROJECT_CONTEXT.md` existed in the source checkout; this file was created in the isolated branch as required.
- Implementation adds `app/services/qm_agent.py`, `Settings.qm_authorized_url`, `/qm-agent`, `/api/qm-agent/status`, conditional sidebar navigation, and a standalone-origin link with `noopener noreferrer` and `no-referrer`. `WORKSPACE_MANAGER_QM_AUTHORIZED_URL` fails closed unless it is a public HTTPS DNS origin at port 443/root; health probes only `127.0.0.1:28082/healthz` without following redirects or reading the body.
- Approved feature contract: `specs/features/qm-agent-link.yaml` (`FEAT-QM-AGENT-LINK`); no ProjectFlow Task ID was supplied/created, so there is no persisted Task-to-spec trace pointer.
- Verification: `scripts/preflight.sh` and `scripts/build.sh` passed; `SpecRegistry(Path('specs')).load()` loads the QM feature. `tests/test_qm_agent.py`, `tests/test_sidebar_nav.py`, and `tests/test_b01_authn.py` passed together (49 tests; existing pytest/slowapi deprecation warnings and tmp cleanup warnings only).
- `tests/__init__.py` plus `pyproject.toml`'s pytest `pythonpath=[".", "tests"]` are included because this checkout's tests mix `tests.*` imports with bare `conftest`/test-module imports, and an unrelated installed top-level `tests` package otherwise prevented collection.
- Full `scripts/test.sh` was stopped after ~45 minutes at ~63% due sustained resource load; seven failures had appeared. The first failure was reproduced alone: `tests/test_action_feedback.py::test_sandbox_provision_runs_in_background_and_is_visible_as_provisioning` (asserts `settled`, got `None`). No changes were made to that sandbox code/test. Full-suite result is incomplete; do not claim pass.
- A temporary ProjectFlow app using a fresh `/tmp` DB returned 200 for `/qm-agent`, `/api/qm-agent/status`, and live loopback QM health; it was stopped and its temporary DB/state removed. Chrome Harness/DevTools MCP timed out, and standalone Chromium crashed its GPU process, so browser QA is not verified. No remote endpoint/link was set or opened.
- The existing `workspace.mesflow.net` tunnel maps to ProjectFlow port 8765; an unauthenticated `curl` to `/tasks` returned 200, so this was not accepted as proof of a protected gateway. No QM-specific route or access policy was found. QM source config still has `publicUrl=http://localhost:28082`.
- Remote acceptance requires an admin-approved dedicated HTTPS host and Access allow policy, loopback ingress to port 28082 only, aligning QM `publicUrl` and derived OIDC callback with that host, then setting `WORKSPACE_MANAGER_QM_AUTHORIZED_URL`. Remote auth/cookies, SSE/WebSocket, forwarded host/proto, and agent reply remain unverified. Rollback: unset the ProjectFlow URL to hide the feature; disable only the dedicated gateway route if one is later created.
