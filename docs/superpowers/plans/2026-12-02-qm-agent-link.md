# QM Agent Link Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a disabled-by-default, auth-aware ProjectFlow entry to a separately hosted QM Agent.

**Architecture:** Configure only a validated HTTPS origin. ProjectFlow probes QM's loopback health endpoint and links the browser directly to QM on its own origin; it never proxies QM traffic.

**Tech Stack:** Python 3, FastAPI, Jinja, pytest.

**Spec:** `docs/superpowers/specs/2026-12-02-qm-agent-link-design.md`

## Global Constraints

- Never bind QM beyond loopback or configure an unauthenticated public route.
- Never forward QM credentials through ProjectFlow.
- Do not use a subpath or reverse proxy.
- Keep the feature disabled unless a valid operator-configured authorized HTTPS origin exists.
- Preserve production and unrelated local changes.

## Review Focus

- Malformed origins: reject HTTP, IP/local hosts, userinfo, path, query, fragment, and non-443 port.
- Missing origin: no navigation, no page, no health probe.
- Required authentication: anonymous status gets 401 and page redirects to login.
- QM unavailable: expose only unhealthy state; do not follow redirects or reveal response bodies.
- Streaming/callback compatibility: direct-origin navigation only; admin must align QM `publicUrl` and gateway before remote use.

---

### Task 1: Safe QM origin and health probe

**Files:**
- Create: `app/services/qm_agent.py`
- Modify: `app/config.py`
- Test: `tests/test_qm_agent.py`

**Interfaces:** `normalize_authorized_qm_origin(value) -> str | None`; `qm_local_health_ok() -> bool`; `Settings.qm_authorized_url: str | None`.

- [x] Write tests for accepted canonical origin, rejected URL classes, and fixed-loopback health.
- [x] Run focused tests and confirm missing-module/behavior failures.
- [x] Implement URL validation and fixed-loopback, no-redirect health check.
- [x] Run focused tests.

### Task 2: Protected page, navigation, status API

**Files:**
- Modify: `app/main.py`, `app/templates/base.html`
- Create: `app/templates/qm_agent.html`
- Test: `tests/test_qm_agent.py`

**Interfaces:** `GET /qm-agent` renders only with a configured origin; `GET /api/qm-agent/status` returns `{configured, healthy}` and is auth-guarded in required mode.

- [x] Test disabled state, safe external link, health result, and anonymous required-mode rejection.
- [x] Run focused tests and confirm failures.
- [x] Add auth-aware rendering, status API, and `noopener noreferrer` external link.
- [x] Run focused and sidebar tests.

### Task 3: Operational handoff and full verification

**Files:**
- Create/update: `docs/QM_AGENT_LINK.md`, `PROJECT_CONTEXT.md`, `specs/features/qm-agent-link.yaml`, `specs/SPEC.yaml`

- [x] Document gateway, QM `publicUrl`/OIDC callback, ports, rollback, and current blocked remote state.
- [ ] Run focused tests, project suite, preflight, and browser QA. (Focused/preflight pass; full suite incomplete with an unrelated reproducible sandbox timing failure; browser tooling failed.)
- [x] Record only verified branch, test, and runtime evidence.
