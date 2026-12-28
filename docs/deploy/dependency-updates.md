# Dependency updates on VM117

How the Python environment of the production host is updated, switched and rolled back.
Tested as a rehearsal on 2026-12-26 in an isolated copy (`~/sec-test/prodsim`).

## What is installed how

| Item | State |
|---|---|
| Package manager | pip in a venv, `/home/michael/obsidian-web-mcp-fork/venv`; no uv, no Poetry |
| Runtime | system CPython 3.12 (`.python-version` in the checkout says 3.14 and is not used) |
| This package | editable install of `/home/michael/obsidian-web-mcp-fork` |
| Users of this venv | `obsidian-mcp` (8420, through `guarded-mcp-launch.py`), `obsidian-mcp-website` (8422), `obsidian-mcp-semantic-reindex` and `-reindex-full` |
| Lock | `requirements/production.txt`, all versions with hashes |

`obsidian-mcp-cos-test` (`/opt/obsidian-cos-test/venv`) and `obsidian-mcp-upstream` have
their own environments. This procedure does not touch them.

## Open advisory

Pillow GHSA-rr9w-vmjp-9cg9 (moderate): `ImageMath` division or modulo of INT32_MIN by -1
ends the process with SIGFPE. 13.0.0 is affected; no fixed release on 2026-12-26. Reached
only by code that calls `ImageMath` on foreign images. Neither this server nor any
installed package outside Pillow does, and the server embeds text only. Take the next
Pillow release that names the fix, within the fastembed bound (`pillow<14` since 0.9.1).

## Making a new lock

fastembed, onnxruntime and tokenizers decide whether the existing vectors stay valid.
Compare embeddings of the old and the new environment before changing one of them.

```bash
uv pip compile pyproject.toml --extra semantic --extra dev \
  --python-version 3.12 --python-platform x86_64-manylinux_2_28 \
  --only-binary :all: --generate-hashes --no-annotate --no-header \
  -o requirements/production.txt --upgrade-package <name>
```

uv keeps every version already in the output file except the named one. Put the comment
header back afterwards.

## 1. Prepare (service keeps running)

As `michael`. `N` names the new environment; it must not exist yet.

```bash
cd /home/michael/obsidian-web-mcp-fork
N=2026-12-26
git status --short; git rev-parse HEAD          # must be clean; note the commit
git fetch origin
mkdir -p venvs && python3 -m venv venvs/$N
git show origin/main:requirements/production.txt > venvs/$N/requirements.txt
venvs/$N/bin/python -m pip install pip==26.3.1
venvs/$N/bin/python -m pip install --require-hashes --only-binary :all: --no-deps -r venvs/$N/requirements.txt
venv/bin/python -m pip freeze --all > venvs/before-$N.freeze.txt
```

## 2. Activate (needs approval)

Not between 22:00 and the end of the reindex (Sunday about 3.5 h). First show a fresh PBS
backup of guest 117, taken after the last change, with verification state.

As root:

```bash
systemctl is-active obsidian-mcp-semantic-reindex obsidian-mcp-semantic-reindex-full   # both: inactive
su - michael -c '
  set -e
  cd /home/michael/obsidian-web-mcp-fork; N=2026-12-26
  git merge --ff-only origin/main
  venvs/$N/bin/python -m pip install --no-deps -e .
  venvs/$N/bin/python -m pip check
  mv venv venvs/before-$N
  ln -s venvs/$N venv
' && systemctl restart obsidian-mcp obsidian-mcp-website
```

The `mv` is only right while `venv` is a directory. Later updates replace the link with
`ln -sfn venvs/<N> venv`. A running process is not affected before its restart, but do
not leave a gap between the switch and the restart.

## 3. Check

```bash
for p in 8420 8422; do
  curl -s -o /dev/null -w "$p health %{http_code}\n" http://127.0.0.1:$p/health                      # 200
  for host in "127.0.0.1:$p" "127.0.0.1:$p/health?"; do
    curl -s -o /dev/null -w "$p no token, Host $host: %{http_code}\n" -H "Host: $host" \
      -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
      -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' http://127.0.0.1:$p/mcp                    # 401, 401
  done
done
curl -s http://127.0.0.1:8420/health | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["status"], d["semantic"])'
for s in obsidian-mcp obsidian-mcp-website; do tr '\0' ' ' < /proc/$(systemctl show $s -p MainPID --value)/cmdline; echo; done   # venvs/<N>/bin/python
su - michael -c 'cd /home/michael/obsidian-web-mcp-fork && venv/bin/vault-semantic verify --shallow' | grep message
```

Then through the normal client: connect, list the tools, `vault_read`, `vault_search` and
`vault_semantic_search`. Read only. The nightly incremental run at 22:00 is the first
write with the new environment; its log has to show most chunks as reused.

## 4. Roll back

Environment only (keeps the middleware fix, which also works with the old packages):

```bash
su - michael -c 'cd /home/michael/obsidian-web-mcp-fork && ln -sfn venvs/<previous> venv' \
  && systemctl restart obsidian-mcp obsidian-mcp-website
```

`<previous>` is the environment `venv` pointed to before the switch. The one from before
2026-12-26 was deleted on 2026-12-28; only its package list is left
(`venvs/before-2026-12-26.freeze.txt`).

Environment and code: additionally `git checkout --detach <noted commit>` before the
restart. This reopens CVE-2026-48710. `venv` and `venvs/` then show up as untracked,
because the old `.gitignore` does not list them; do not run `git clean`.

The index needs no step in either direction: old and new environment read and write the
same generations. Keep `venvs/before-<N>` until the next Sunday full rebuild has passed.

## Maintenance gate

The collector reads package versions from `venv/lib`; the symlink does not change that.
It recognises `uv.lock` and a `requirements.txt` in the project root as locks, but not
`requirements/production.txt`. Until it does, it compares sources and `pyproject.toml`
only, and the pins are not checked. After a switch the reference commit in the gate has
to be moved to the deployed commit, otherwise the next report shows a deviation.
