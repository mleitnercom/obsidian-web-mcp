# Maintenance

How a release gets into production and back. Commands: `docs/deploy/dependency-updates.md`.
Health, logs and recovery: `docs/deploy/operations-runbook.md`.

## Release

1. Name the commit and what it changes. Build the environment from
   `requirements/production.txt` with hashes, next to the running one.
2. Compare the running commit and the installed packages with the last release. Clear up
   differences first.
3. Test in isolation: connection, tool list, an allowed read, text and semantic search,
   refusal without a token and with a manipulated `Host` header. Test the way back too.
4. With approval, show a fresh, verified backup of exactly this guest. Then switch the
   main server and the website instance. Not while a reindex runs, and leave other guests alone.
5. Check access, function and monitoring. On failure go back to the previous environment
   and check again.
6. Record commit, lock file, test results and way back. Move the reference commit of the
   maintenance gate and compare with its next inventory. A commit or push alone does not
   change the reference.

## Dependencies

`pyproject.toml` holds the bounds and security floors, `requirements/production.txt` the
exact versions. Change both in one commit. Environments of other instances on the same
host are separate and are not updated by this procedure.
