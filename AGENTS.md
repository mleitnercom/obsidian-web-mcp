# Release standard for coding agents

Applies to every agent working in this repository. `CLAUDE.md` imports this file.

Read `SECURITY.md` and `MAINTENANCE.md` before changing anything. If there are several
checkouts, first establish repository, branch, running service and target. Keep parallel
work intact and take over only your own, checked paths.

- The source of a release is a verifiable Git commit with its dependencies. Each
  application gets its own approved state. Never move to the newest branch tip by itself.
- Before a rollout, compare source, active files, lock files and installed versions.
  Explain a deviation before overwriting it. A hotfix made in production goes back into
  Git as a tested change. The running state is never a reference unchecked.
- Maintain project and lock files together. Protect security fixes against a later
  downgrade. A change on the server alone is not a release.
- Before acting in production, check scope, backup and way back. A report is not an
  approval to install. Document a change of the reference commit separately. If a state is
  unclear, hold back only the change it affects.
- No secrets, private data, database copies, live logs or access keys in Git. This
  repository is public.

## This project

- Test through `build_app()` and the registered tools, not through a stand-in.
- The GitHub CI installs `.[dev]` without faiss and skips the semantic tests. Changes to
  search or the index need a run with `VAULT_TEST_REQUIRE_TOOLS=1`, see `docs/testing.md`.
- Tests use synthetic notes. No reindex of a real vault and no change to real notes.
