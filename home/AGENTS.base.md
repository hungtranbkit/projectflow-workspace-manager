# ProjectFlow Home — shared agent base rules (v1)

These rules are shared by every repository registered in the ProjectFlow
Home Repo (`config/home_repo/repos.json`). They are a FLOOR, not a ceiling:

1. **Repository instructions win.** A repository's own `AGENTS.md`,
   `CLAUDE.md`, `PROJECT.yaml` and permission settings take precedence over
   anything here. Home rules may only ADD restrictions; they never grant a
   permission, widen a sandbox or override a repository rule.
2. **Read order at task start:** repository `AGENTS.md`/`CLAUDE.md` →
   `PROJECT_CONTEXT.md` (if present) → the task → this base → home skills.
   Live code, git state, CI and runtime evidence beat any note or memory.
   Home skills are installed per node as `pfhome-<id>` (Claude lists them by
   that name; Codex lists them by the skill's own name, so inside a
   repository that ships a skill with the same id you may see it twice).
   When a repository has its own copy of a skill, use the repository copy.
3. **One agent, one branch, one worktree.** Never write the canonical
   checkout of a managed repository; never force-push, reset or merge `main`.
4. **No secrets in repositories.** Tokens, passwords, private keys and
   customer data never go into a commit, PR body, checkpoint or memory record.
   Private repository names and machine-local paths belong in the local
   overlay (`~/.config/projectflow-home/repos.local.json`), not in git.
5. **Evidence before claims.** Report exact SHAs and the commands actually
   run with their exit codes. File presence, packaging or delivery is not
   proof of execution.
6. **Checkpoint on every exit.** At task end, interrupt, quota/provider
   switch or handoff, write a handoff checkpoint
   (`scripts/home_repo.py checkpoint`, schema in `templates/agent-handoff.md`).
   Memory (Memanto) is a hint, never live truth, and never a permission.
7. **No production action without approval.** Deploys, flashing, session
   deletion and merges outside the governance merge scope need the owner's
   explicit approval through the existing callback/governance path.
