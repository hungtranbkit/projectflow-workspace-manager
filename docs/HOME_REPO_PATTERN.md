# Home Repo pattern (ProjectFlow Harness)

One versioned **home bundle** of shared agent rules, policies, skills, tools and
templates lives in ProjectFlow and is consumed by every registered repository and
every agent node. Repositories keep their own instructions and permissions; the
home bundle only adds a floor.

Status: code + tests only. **Nothing is enabled or installed on any node.** Both
flags default OFF, no route, no DB migration, no service restart.

## Audit (2026-12-05, main fe93ffa)

| Already existed | Gap the pattern closes |
| --- | --- |
| `.agents/skills/*` + `.claude/skills` symlinks, `config/agent_skills_registry.json`, `/skills` (PF skills v1) | No version pin across nodes. Each node had ad-hoc skill dirs (`~/.claude/skills`, `~/.codex/skills`) with no digest, rollback or inventory |
| `config/governance/policy.json` (merge_scope / read_only), `templates/agent-handoff.md`, `pr_governance release --checkpoint` | No repo registry tying repos to shared rules; handoff JSON only through the PR ledger, no node-local or memory mirror |
| Builder prompt adds repo `AGENTS.md` + skill guidance (flag) | No provider-specific (Claude vs Codex) context that says which repo file wins |
| Memanto pilot gateway + terminal-mcp adapter #168 (flag OFF) | No ProjectFlow-side checkpoint mirror |
| A separate shared standards catalog repository (private, so not named here) | Referenced through the local overlay, not vendored |

Avoided overlap: no change to the orchestration/fence/bridge stack (PF #137–#145, TMCP #154/#169/#172/#173), `agent_harness_*`, `TaskDecisionService`, dispatch or Terminal MCP. One additive line in `render_agent_prompt` behind a flag.

## Pieces

| Piece | Files |
| --- | --- |
| Bundle manifest + lock | `home/HOME.json`, `home/home.lock.json` (sha256 per file + bundle digest) |
| Shared AGENTS base | `home/AGENTS.base.md` |
| Policy (deny-only, never grants) | `home/policies/agent-baseline.json` |
| Skills | referenced in place: `.agents/skills/<id>` (no copy) |
| Repo registry | `config/home_repo/repos.json` (public only) + local overlay `~/.config/projectflow-home/repos.local.json` |
| Pins | `config/home_repo/pins.json` (channel → version + digest; node → channel) |
| Library / CLI | `app/services/home_repo.py`, `scripts/home_repo.py` |
| Dashboard | Home panel on `/skills` (single-user mode only; hosted shows unavailable) |
| Tests | `tests/test_home_repo.py` (in the required `fast` tier) |

### Bundle 1.1.0 — UNICODE-001 (2026-12-06, on top of #146 bundle 1.0.3)
Adds the home skill `unicode-audit` (catalog `projectflow-ops`, both providers) and base rule 8 in
`home/AGENTS.base.md`: every review/audit/release check that touches text applies the UTF-8 integrity audit
from `docs/HOME_UNICODE_AUDIT.md` (PASS/FAIL/NOT RUN/N/A, critical corruption = release blocker).
Reference RED/GREEN fixture + negative control: `tests/fixtures/unicode_audit/`, `tests/test_unicode_audit_rule.py`
(fast tier). Plugin catalog version stays 1.0.0 (Builder routing pins it); the bundle version/digest is the pin.

### Precedence rules (must be preserved)
1. Repository `AGENTS.md` / `CLAUDE.md` / `PROJECT.yaml` / permission settings win.
   The context loader points to them by sha256 and never inlines or rewrites them.
2. Effective deny = home deny ∪ repo `extra_deny`. A repo or the local overlay can add
   restrictions, never remove one; `grants` must be empty (a policy that grants is
   rejected); the overlay cannot change a repo's GitHub identity or relax `automation`.
3. `automation` in the public registry must agree with governance policy
   (`validate` and a test enforce it).
4. A repo-native skill with the same id is NOT hidden natively (verified 2026-12-06, see below):
   Claude lists the home copy as `pfhome-<id>` beside the repo's `<id>`; Codex names skills from the
   SKILL.md frontmatter, so inside such a repo it lists `<id>` twice (repo root first). The shared base
   rule says to use the repository copy; the two copies are the same file while the repo pins the same version.

### Context loading (Claude / Codex)
`scripts/home_repo.py context <repo> --provider claude|codex [--json] [--memory]`.
Claude reads `CLAUDE.md` then `AGENTS.md`, skills in `.claude/skills`; Codex reads `AGENTS.md`, skills in `.agents/skills`.
Builder prompt hook: `PROJECTFLOW_HOME_CONTEXT=1` (default OFF) adds the block before
the repo's `## RULES`; any home error adds nothing (dispatch never blocked).

### Node sync, pinning, rollback
```
python scripts/home_repo.py canary [--node N]          # read-only, writes nothing
python scripts/home_repo.py sync --node N              # dry-run plan
python scripts/home_repo.py sync --node N --apply      # install pinned release
python scripts/home_repo.py rollback [--apply]
python scripts/home_repo.py link-skills --provider-home ~/.claude/skills [--apply]   # and ~/.codex/skills
python scripts/home_repo.py discover --provider claude --provider-home ~/.claude/skills
```
State: `~/.local/share/projectflow-home/` (`PROJECTFLOW_HOME_STATE`): `releases/<version>-<digest12>/`,
`current` → atomic symlink swap, `state.json` (0600) with history. Sync refuses a source
whose lock is stale or whose version/digest differs from the node's pinned channel; the staged copy is
re-verified before activation. Rollback re-verifies the previous release and refuses a corrupt one.
`link-skills` creates only `pfhome-<id>` symlinks through `current` (so rollback switches them) and never
touches an entry it does not own. A running agent session is not touched; new skills are seen by new sessions.

Bump a version: edit `home/`, `lock --write`, copy the digest into `pins.json`, PR + CI.

### Native discovery (what Claude / Codex actually load)
`python scripts/home_repo.py discover --provider claude|codex --provider-home DIR` asks the
real CLI, read-only: allowlisted env with a temporary HOME/XDG/TMPDIR (no credential is reachable), and the Claude
prompt is `/cost`, a local command: init event + local answer, 0 turns / 0 tokens / 0 ms API even with real
credentials (verified on Dell). Claude discovery refuses to start when managed policy exists
(`/etc/claude-code`, macOS `ClaudeCode` dir or MDM `com.anthropic.claudecode` profile), an empty temporary cwd (no project settings/hooks),
Claude `--setting-sources user --strict-mcp-config`, and an EMPTY temporary `CLAUDE_CONFIG_DIR` /
`CODEX_HOME` pointing at `DIR` through a `skills` symlink; process group killed on return/timeout, and reads Claude's `system/init` event (`skills`) or
`codex debug prompt-input` (`### Available skills`). No login, no model turn, nothing written outside the
temp dir. Keyring/agent sockets (`DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR`, `SSH_AUTH_SOCK`) are never passed. On macOS discovery is refused for both CLIs: keychain-backed credentials are not hidden by a temporary HOME, so isolation cannot be proven (fail closed). `current` must be the recorded release and verify against its full digest; that one resolved release is the probe target, and it is re-checked after the probe (a swap fails the run). The CLI never reads `DIR` itself: it gets a probe view built at validation time, where each home skill whose `pfhome-<id>` link resolves into the verified release is linked straight to that release dir and other entries to their resolved paths, so a link changed during the probe cannot change what is loaded. `ok` = every installed home skill is seen through a `pfhome-<id>` link that resolves into that verified release (a same-named copy or a link elsewhere counts as missing; Codex policy-hidden skills need the same link).

Verified on Dell (Claude Code 2.1.337, codex-cli 0.171.0) against a temp install:
- Both CLIs follow directory symlinks (`pfhome-<id>` → `current/.agents/skills/<id>`).
- Claude names skills by directory (`pfhome-fix-blocker`); Codex by frontmatter (`fix-blocker`).
- Codex hides `wayfinder` from the model list because its `agents/openai.yaml` sets
  `allow_implicit_invocation: false` (operator-invoked by design); `discover` reports it as
  `hidden_by_policy`, not missing. Claude still lists it (as a slash command; `disable-model-invocation`).
- Provider homes: Claude `~/.claude/skills`, Codex `~/.codex/skills` (`$CODEX_HOME/skills`).

### Checkpoint / handoff / Memanto
`scripts/home_repo.py checkpoint FILE|-` takes the `templates/agent-handoff.md` fields plus `repo` (registry id)
and `reason` (end|interrupt|handoff|progress). It refuses missing branch/head_sha/next_step
(`CHECKPOINT_INCOMPLETE`), redacts secrets (`secret_redaction.redact`), and writes 0600 files under
`checkpoints/<repo>/` plus `latest.json`. With `PROJECTFLOW_HOME_MEMANTO=1`, `PROJECTFLOW_HOME_MEMANTO_URL`
(loopback http or https) and `PROJECTFLOW_HOME_MEMANTO_TOKEN_FILE` set, the checkpoint is mirrored to the
Memanto pilot gateway `/v1/checkpoints` (same body as terminal-mcp's adapter, `source=projectflow-home`,
content idempotency key). Fail-open: 5xx/unreachable → 0600 outbox; 401/403 → `denied`. Half-configured = OFF.
Memory is never live truth and never a permission. The governance ledger release (`pr_governance release`) is unchanged and remains the PR-lifecycle path.

## Rollback of this feature
Flags OFF = no behaviour change. Revert the PR to remove the panel and hook. Nodes: nothing is installed;
if a node was later synced, `rollback --apply` or delete `~/.local/share/projectflow-home` and the `pfhome-*` links.
