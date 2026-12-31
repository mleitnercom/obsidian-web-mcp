# Changelog

All notable changes to this fork will be documented in this file.
This project follows semantic versioning. Release dates use YYYY-MM-DD.

## [Unreleased]

### Fixed

- **A client registration right after a restart no longer drops the stored clients.** `oauth_register` wrote the client store without reading it first. When it was the first OAuth request of the process, the file was replaced by the new client alone, and every other client had to be registered again at its next login. Tokens already issued were not affected. Tests: `tests/test_oauth_client_store_restart.py`.

### Removed

- `requirements/production-fastembed-0.8.txt`, the fallback lock with fastembed 0.8.0 and Pillow 12.2.0. Production does not use it, and it kept versions with known vulnerabilities in the repository. `requirements/production.txt` is unchanged.

## [v0.19.1] - 2026-12-26

### Security

- **The bearer middleware reads the ASGI path, not `request.url.path`.** `request.url` is rebuilt from the client's `Host` header. With Starlette 1.0.0 and `Host: 127.0.0.1:8420/health?` an unauthenticated `POST /mcp` passed the token check (CVE-2026-48710), and the transport's host allowlist accepted it because of the pattern `127.0.0.1:*`. Reproduced on an isolated copy of the production environment: `initialize`, `tools/list` and an SSE `GET` answered without a token. All 36 tools still refused, because the rate limiter rejects a call without an authenticated principal; no note content was returned and nothing was written. The path is now taken from the scope the router dispatches on, as upstream does since jimprosser/obsidian-web-mcp#81. The fix holds with the old and the new Starlette. Tests: `tests/test_auth_path_source.py`.
- **Dependency updates**, hash-locked in `requirements/production.txt`: starlette 1.0.0 to 1.10.0, anyio 4.13.0 to 4.16.0, certifi 2026.2.25 to 2026.11.20, PyJWT 2.12.1 to 2.15.1, cryptography 46.0.7 to 50.0.2, python-multipart 0.0.26 to 0.0.34, pypdf 6.10.2 to 7.4.2, urllib3 2.6.3 to 2.8.1, filelock 3.25.2 to 4.5.3, fsspec 2026.3.0 to 2026.9.0, idna 3.11 to 3.22, pydantic-settings 2.13.1 to 2.16.4, fastembed 0.8.0 to 0.9.1, Pillow 12.2.0 to 13.0.0. One advisory stays open without a fixed release: Pillow GHSA-rr9w-vmjp-9cg9 (`ImageMath` division). Neither this server nor fastembed uses `ImageMath`.

### Changed

- `starlette`, `anyio` and `python-multipart` are declared dependencies with a security floor; `pypdf` needs 7.2.0 or later.
- Production environments are built next to the running one and switched by a symlink: `docs/deploy/dependency-updates.md`.
- `AGENTS.md`, `CLAUDE.md` and `MAINTENANCE.md` describe the release standard; `SECURITY.md` covers dependencies.

## [v0.19.0] - 2026-12-07

### Fixed

- **The semantic cache is written as complete generations.** Until now `_persist_unlocked()` wrote faiss.index, chunks.json, manifest.json, path_index.json and index_meta.json one after the other under their live names. On 16.11.2026 the OOM killer ended a run after faiss.index (99,134 vectors) and before chunks.json (99,015 chunks); the next run could not reuse any vector and embedded the whole vault again. A writer now builds a generation in `generations/.staging-<id>/`, writes `generation.json` last (embedder, dimension, counts, SHA-256 of every file and of the ordered chunk ids), reads the result back as a reader would, renames it into place and only then replaces `CURRENT` atomically. Readers resolve `CURRENT` once and read every file from that directory. Layout and rules: `docs/configuration.md`, "The semantic cache".
- **A failed load no longer builds inside the server.** `_load_unlocked()` started a full rebuild in the calling process when a file did not parse. Now a generation that fails verification is refused; the server serves its parent generation and says so in `/health` (`semantic.note`), or switches semantic search off with the reason. Every other tool keeps working.
- **Empty notes are not changes.** A note without chunks (empty, frontmatter only, unparsable frontmatter) was left out of the manifest and found changed on every run: 27 notes in each run on 18.11.2026. Every readable note is now in the manifest; a note that is not valid UTF-8 is neither indexed nor reported changed.
- **One writer at a time.** Manual, nightly, weekly and (opt-in) server-side reindexing take one file lock; `vault-semantic reindex` waits up to `--lock-timeout` seconds (default 3600). A generation a reader is loading is never removed; kept are `CURRENT` and its parent.
- **Rate limiting uses monotonic windows** (`e4fe19e`): a wall-clock jump no longer stretches or resets a window, a refused call does not use quota, and `retry_after` reports the real wait. Tests: `tests/test_rate_limit_clock.py`.

### Changed

- **Less memory.** Chunks are written and read as JSON lines, one at a time; the 310 MB indented `chunks.json` was parsed as a whole. Chunks no longer carry a token list (nothing read it). BM25 reads its corpus as a generator. The maintenance job (`vault-semantic reindex`) loads neither the FAISS index nor BM25: vectors of unchanged notes are read from the previous generation's file and the new file is written block by block. Measured on VM117 with the production cache (99,571 chunks): the server-side load holds 1,249 MiB RSS (the 0.18 server process held 3,125 MB of cgroup memory); a change run writing a new generation peaks at 834 MiB; a run without changes at 402 MiB and writes nothing. chunks.jsonl is 115 MB instead of 310 MB. In production on 18.11.2026 the weekly full rebuild (99,574 chunks, 3.4 h) peaked at 1.2 GiB unit memory without swap; the last full rebuild with 0.18 peaked at 2.5 GiB with 378 MiB swap. The following change run (21 notes) embedded 535 chunks, reused 99,092 and took 80 s.
- `vault-semantic verify` checks the current generation (`--shallow`: structure and sizes) and exits 1 if it fails. `vault-semantic status` lists the generations.

### Upgrade

The flat cache of 0.18 is served as it is until the first `vault-semantic reindex`, which writes it out as the first generation and reuses its vectors. A flat cache has no seal; before its vectors are served or reused, 32 evenly spread chunks are embedded again and must match (on the production cache: lowest similarity 1.0000). A cache whose rows are shifted against its chunks fails that and is rebuilt. The flat files are left untouched for a rollback to 0.18.

Monitoring that dates the index by its files' modification times has to date a generation by its `generation.json`: a full rebuild writes `chunks.jsonl` when it starts and seals the generation hours later.

### Tests

`tests/test_index_generations.py` (40, real FAISS, BM25, files, locks and child processes): a writer SIGKILLed after each of eight steps and while embedding leaves exactly the old or the new generation, and the next run reuses the vectors and removes the leftovers; a write error publishes nothing; a generation that fails its own read-back is never published; eleven kinds of damage are refused, among them the 16.11 mix with equal counts and files reordered with intact per-file order, and the parent is served and named in `/health`; with every generation damaged only semantic search stops and `vault_read` works; a second writer waits or gives up, two writers at once are serialised, readers always see one whole generation while writers publish, a generation being read is not removed; empty notes; the flat cache served, migrated and, with shifted rows, refused; the maintenance job reads no FAISS index and builds no BM25. Each of 16 protections removed on its own fails at least one test (Linux). Full suite on VM117 with `VAULT_TEST_REQUIRE_TOOLS=1`: 707 passed, 0 skipped.

In production since 18.11.2026. On 06.12.2026 a shutdown from the hypervisor ended the weekly full rebuild after 45,056 of 103,977 chunks. `CURRENT` still named the previous generation, which the server loaded after the boot; the next run embedded 1,129 chunks, reused 102,858 and published the next generation, and no staging directory was left.

## [v0.18.1] - 2026-10-23

### Fixed

- **The token response tells clients how long the token really lives.** The access token is `VAULT_MCP_TOKEN` itself and stays valid until it is rotated, but the token endpoint answered `expires_in: 86400`. ChatGPT honours that and, with no refresh grant here, asked for a new login every day; the journal shows a new authorization almost daily since 11.10. Both grants now answer 365 days. Rotating the token still ends it at once. Tested through `build_app()`: both grants advertise a year and the issued token passes the bearer middleware; both tests fail on v0.18.0.

## [v0.18.0] - 2026-10-22

### Fixed

- **The keyword half of the hybrid semantic search sees the query.** The query was split on whitespace only while the chunks were tokenized on `[A-Za-z0-9_]+`, so a query word with a hyphen, an umlaut or trailing punctuation (`netscaler-forensik`, `prüferbank`, `verlieren?`) matched nothing. The query now goes through the chunks' tokenizer.
- **Umlaut words are one word.** The tokenizer is `\w+` (letters, digits and underscores in any script); `[A-Za-z0-9_]+` cut every word with an umlaut or ß in two. BM25 is built from the stored fields with the current tokenizer, so the existing cache works without a reindex.
- **The ranking no longer depends on `max_results`.** The semantic candidates were `max_results * 4`, and a keyword match outside them scored 0 for meaning. Each signal now contributes its top 200, a keyword candidate outside the semantic top 200 gets its real similarity from the index, and ties order by chunk id, so asking for more results extends the list without reordering it.
- **BM25 scores map to chunks by row.** Chunks without tokens were left out of the BM25 corpus while scores were matched to chunks by position, so one empty chunk would shift every later score onto its neighbour. The production index has no such chunk.

Found by a known-item comparison (16.10.): 20 questions on random passages of random notes plus the real client queries, and 10 earlier ones. Measured with this code on a copy of the production cache (85,032 chunks), hybrid, 10 results: target in the top 5 for 13 of 20 questions instead of 8, MRR@10 0.54 instead of 0.38; on the earlier 10, 3 instead of 2. Queries whose top 10 changed when 20 results were asked for: 0 of 30 instead of 22. Seven questions improve, three get worse (English questions full of function words, which the keyword half now sees). Same change as obsidian-vault-mcp-ext v0.7.0. Tests: `tests/test_semantic_hybrid_ranking.py`, 11, with real FAISS and BM25; all 11 fail on v0.17.0.

## [v0.17.0] - 2026-10-08

### Added

- **Text writes keep a note's frontmatter readable.** A write to a `.md` note that would turn readable (or absent) YAML frontmatter into unreadable frontmatter is refused, with a message that says what to quote, and the file stays as it was. Found in October: three notes written through `vault_write` and `vault_str_replace` carried an unquoted value with ": " (`stand: 2026-10-07 (note: details)`); the write went through and the frontmatter index and the semantic index then dropped the notes without a word. The check sits in `write_file_atomic`. Tested through `vault_write`, `vault_edit`, `vault_str_replace`, `vault_patch`, `vault_batch_replace` (per item), `vault_append` and `vault_template_apply`; daily notes write through `vault_append`, recurring materialization through `write_file_atomic` itself. `vault_create_note` also checks with the indexes' parser (python-frontmatter), because ruamel accepts some YAML it refuses, such as an unknown `!tag`. A note whose frontmatter is already unreadable stays editable, so it can be fixed. Verbatim file transfers (import, upload, encoding repair) are not checked.

## [v0.16.0] - 2026-09-26

### Changed

- **An incremental semantic reindex embeds only new and changed files.** `vault-semantic reindex --mode incremental` detected changed files correctly and then re-embedded every chunk of the vault, so on the live vault it took as long as a full rebuild: 8 h for 72,000 chunks. Chunks of unchanged files now keep their vector from the existing index; only chunks of new, changed and renamed files are embedded. The same applies to the debounced live refresh (`VAULT_SEMANTIC_AUTO_REINDEX`). Measured on a copy of the production cache against the live vault: 274 changed and 19 deleted files, 5,986 chunks embedded and 67,545 kept, 41 min instead of about 8 h; chunks equal a full chunking of the same vault, kept vectors are bit-identical, new ones equal the real model's. The result reports `embedded_chunks` and `reused_chunks`.
- **The cache records its embedder** in `index_meta.json` (backend and model). Vectors are kept only when the record matches the current embedder and the index lines up with the chunk list. Another model, a missing or unreadable record (every cache written before this version) or a mismatched index means every chunk is embedded again, so vectors of two models never share one index. The first incremental run on an old cache therefore still takes as long as a full one; a full rebuild writes the record.

## [v0.15.3] - 2026-09-25

### Fixed

- **Atomic writes stage under a dot name.** `write_file_atomic`, `write_bytes_atomic` and `write_file_from_path_atomic` staged the new bytes in mkstemp's default `tmpXXXX.tmp` next to the target. Obsidian Sync picked those files up and logged ENOENT when the rename made them vanish (backlog since 14.05.2026, noise only). The temp file is now `.~mcp-XXXX.tmp`, hidden from Obsidian and its sync; the rename stays atomic.

## [v0.15.2] - 2026-09-25

### Fixed

- **Note content is written byte for byte.** The input models of `vault_write` and `vault_create_note` stripped surrounding whitespace from every string field, content included, so every note written through them lost its trailing newline, and a note starting with indented text lost the indent. Family Intake noticed it when appending to a freshly created task. `content` is now taken verbatim in both; paths are normalised as before. The model is upstream's, so upstream has the same behaviour.

## [v0.15.1] - 2026-09-25

### Fixed

- **Partial OCR: blank pages are a result, failed pages are not cached.** The warm run over 55 mixed PDFs refused 5 as `page_contract_violation`: their scanned pages were genuinely blank (separator sheets, empty backs), every label arrived without text, and the merge treated "no text anywhere" as a broken contract. Nothing was cached, so each read ran OCR again, up to 40 s. A labelled page without text now counts as read and blank, and the result is cached. The wrapper labels a page it could not render or read `PAGE <n> FAILED`; such a result is answered but not cached, so a passing failure does not become permanent. Output without any label is still refused.

## [v0.15.0] - 2026-09-25

### Changed

- **`vault_create_note` works without a policy.** It was inert until `VAULT_CREATE_NOTE_PATH_PATTERN` was set, and production's only policy was written for one client (Family Intake). The generic name invited every other client, and the policy refused them field by field without saying what would pass: three failed sessions, 17.09.2026. Unconfigured, the tool now creates any `.md` note that does not exist yet, with or without frontmatter; broken or non-mapping frontmatter is still refused, the parent folder must exist, and nothing is ever replaced. That is strictly less than `vault_write` can do under the same token. The `VAULT_CREATE_NOTE_*` settings remain as optional narrowing; a client with a fixed form checks its own form. `create_note_disabled` is gone.
- `VAULT_CREATE_NOTE_MAX_BYTES` defaults to `0`, meaning `VAULT_MAX_CONTENT_SIZE`: a stricter create-only limit pushed long notes towards `vault_write`, which overwrites.
- The tool description tells a model that `note_exists` means nothing changed and that `vault_write` is not the fallback.

## [v0.14.0] - 2026-09-25

### Added

- **OCR for the scanned pages of a mixed PDF** (`VAULT_PDF_OCR_PARTIAL`, off by default). A contract scan with an e-signature audit trail appended has a text layer on the trail pages only, so the whole-document OCR never ran and the contract stayed unreadable (the Cash-Pooling contract: 3 of 26 pages). With the switch on, only the pages without text go to the OCR command, listed in `VAULT_PDF_OCR_PAGES`; the command labels each page it reads (a form feed, `PAGE <n>`, the text) and the server puts each block in its page's place. Matched by label, not position: tesseract 5.3 prints no page separator, so the old wrapper's single unlabelled stream would have landed on page 2. The merged text is cached in the sidecar, so a second read runs no OCR and `vault_search` finds the scanned pages. Output with text before the first label, an unlabelled block, a page that was not requested or one labelled twice is not merged, and a failed run leaves the PDF exactly as readable as before: text layer only, the reason in `metadata.ocr`.
- **The production OCR wrapper is in the repo** (`docs/deploy/obsidian-mcp-pdf-ocr.sh`), with `VAULT_PDF_OCR_PAGES` support and the page labels.

### Changed

- The PDF environment test isolates the environment: it uses an unencrypted scan, so on v0.13.2 it fails on the leaked secrets and not on the owner-password refusal.

## [v0.13.3] - 2026-09-24

### Fixed

- **PDFs with only an owner password are read.** Such PDFs (print or copy restrictions) open with the empty user password, but pypdf keeps `is_encrypted` True after that succeeds, and `read_file` treated the flag as failure. They were refused, text layer or not, and a scan never reached OCR (a 26-page contract in the vault). Only a failed `decrypt("")` refuses now; a PDF that needs a user password still does.
- **Programs that parse vault content no longer get the server's secrets.** The PDF and image OCR commands and ripgrep ran with a copy of the server environment, `VAULT_MCP_TOKEN` and the OAuth secret included. They now get an allowlist (`child_env.py`): what a program needs to start and find its data, the `VAULT_*OCR*` tuning variables the wrapper reads, and the per-file variables. A `RIPGREP_CONFIG_PATH` in the server environment no longer steers the search either. The post-write hook keeps the full environment on purpose: it is the operator's automation, parses no vault content, and may need things like `SSH_AUTH_SOCK`.

## [v0.13.2] - 2026-09-17

### Changed

- **MCP SDK cap raised from `<1.27` to `<2`.** The `<1.27` pin (14.04., "cowork stability") was never tied to a documented failure. 1.27 to 1.30 still ship `mcp.server.fastmcp`; SDK 2.x removed it, which is what `<2` guards against (same bound as upstream #68). The suite passed on 1.29.0 in August and on 1.30.0 on the server (561 passed, 0 skipped); production moves to 1.30.0. Rollback is reinstalling with the old pin.

## [v0.13.1] - 2026-09-16

### Changed

- **Upload bodies stream to disk.** The upload route collected a raw body in a bytearray and read a multipart part whole, so an upload of the grant's size sat in memory, up to `MAX_BINARY_SIZE` (100 MB in production). The body now goes into a temp file in the upload's staging dir as it arrives, hashed on the way, and a multipart part is copied across in 1 MB chunks. `commit_direct_upload` takes the staged file instead of bytes and runs in a worker thread.

### Fixed

- **One upload URL writes once, also under concurrency.** With the commit in a worker thread, two requests on the same URL could both pass the "already used" check and both write. The grant is now claimed atomically (`mkdir`) before the write; a commit refused before writing (wrong Content-Type, checksum mismatch) releases the claim, so the URL stays usable.
- **The audit record of an overwriting upload carries the size and checksum before.** It recorded `null`.

### Tests

`tests/test_upload_streams_to_disk.py` observes streaming rather than inferring it: while chunk k is pulled, the part file must already hold the k-1 chunks before it. Against v0.13.0 the streaming, multipart and audit tests fail on their assertion. The race test carries its own negative control, the commit step without the claim, where both requests reach the vault write.

The same design is the basis of the upstream rework of #64 (branch `feat/signed-upload-v2`).

## [v0.13.0] - 2026-09-16

Three defects, all live in production, all verified against real data before and after. None was an outside attack; each survived because a test exercised a substitute rather than the thing production runs. That is the subject of `docs/testing.md`, added the same day.

### Security

- **Text writes can no longer replace a binary.** `read_file` is also the read half of `vault_edit`, `vault_append`, `vault_batch_frontmatter_update` and `vault_write(merge_frontmatter=True)`. It extracted text from PDFs and OCR'd images for every caller, and those tools wrote the extracted text back over the binary. Verified on a real 907 KB screenshot: `vault_append` left 947 bytes of OCR text and then reported an error, because it re-read the file it had just destroyed. A before/after probe with identical code showed the scope was wider than OCR: a PDF with an ordinary text layer was destroyed by 5 of 5 write tools, so every extractable PDF in the vault was exposed, not only scans.

  Two layers now. `write_file_atomic`, the chokepoint every text write passes, refuses binary targets, so the guard also covers tools added later. And `read_file(extract_binary=False)` by default; only `vault_read` and `vault_batch_read` pass `True`. Surfaced by upstream review of #63.

- **Hardlink guard on every path that reads vault content.** v0.10.0 was reported as closing the hardlink escape and did not. An inventory of every place that reads or enumerates vault files found six unguarded paths, including the ripgrep search backend, which is the one production uses and which had been reported upstream in June (#39). Now guarded: the ripgrep backend (drops a hardlinked file's matches whole), the frontmatter index (build and per-path update), the semantic index (one decision point for all three indexing paths), analytics, the markdown encoding scan and repair, and signed download URLs at issuing and at redemption.

  The encoding repair was worse than a read leak: it rewrites with `path.write_text()`, in place, so on a hardlink it wrote *through* the link and altered the file outside the vault. Proven against the old code.

- **The upload route validates the grant before reading a single body byte.** It read the whole body and checked the signature afterwards, so anyone on the internet could make the server buffer up to `MAX_BINARY_SIZE` (100 MB in production) per request without a valid URL. Now: id, expiry, signature and single use are checked with no body read; the body is capped by the grant's `max_size_bytes`, not the global limit; a raw body is streamed and cut off at the first chunk past the cap; multipart requires a declared length. `commit_direct_upload` re-checks the grant immediately before the write, so two requests on one URL cannot both succeed. Rejected grants are logged, not audited, so an unauthenticated flood cannot grow the audit log. Reported upstream in the review of #64.

### Fixed

- A multipart `file` part without a filename parses as a string; the upload route called `.read()` on it and answered 500. Found by running the new tests against the old code.
- The staging sweep for uploads and downloads removed any old directory under its root. It now removes only real directories named like an id and never follows a symlink.

### Changed

- `read_file` extracts from binaries only with `extract_binary=True`. Direct callers of the helper that relied on extraction must pass it; the registered tools are unaffected.

### Tests

Every new test proves the hazard before asserting the protection, and was run against the old code to show it fails there for the right reason:

- Binary writes: 5 of 5 write tools destroyed a real PDF before, 0 of 5 after.
- Hardlinks: the same content sits in the vault as an ordinary copy and as a hardlink; each path must return the copy and not the link. Against the old code 7 of 8 local tests fail, every one on a guard assertion; the one that passes is the Python backend, which v0.10.0 did cover.
- Upload: assertions are on the bytes the application pulls, counted at the ASGI boundary, because status codes alone pass on the old code too. Old code read 2 MB before refusing a bad signature and pulled all 64 streamed chunks past a 1 KB cap; new code pulls 1.

Server run with `VAULT_TEST_REQUIRE_TOOLS=1`, from an isolated clone of the branch with its own venv (the production venv would have imported production code): 554 passed, 0 skipped.

## [v0.12.0] - 2026-09-09

### Added
- **`vault_search` matches note names and paths, not only contents.** A note called `Trips/2026/NYC.md` was invisible to a search for `"NYC"` unless its body happened to repeat the word, while Obsidian's own quick switcher matches paths. A client that refers to a note by name hits that gap constantly.

  Name hits come first, tagged `"match_type": "filename"` with `line_number: null` and the relative path as `match_context`; content hits follow, tagged `"match_type": "content"` and otherwise unchanged. The whole relative path is matched, so `"2026"` also finds `Trips/2026/NYC.md`. A file matching both ways appears twice on purpose -- the rows answer different questions ("this note is called that" and "here is the passage").

  **Name hits carry their own budget** (`VAULT_SEARCH_FILENAME_RESULTS`, default 5) on top of `max_results`, rather than being taken out of it. Spending `max_results` on names would mean a query whose name matches silently returns fewer content hits than the same query returned before the feature existed; a caller cannot tell that from the response. `0` disables name matching and restores the previous behaviour exactly.

  The name pass honours `path_prefix`, `file_pattern`, `VAULT_INCLUDED_ROOTS` and `EXCLUDED_DIRS`, and applies the same symlink, allowlist and hardlink guards as the content backends -- a name hit must never surface a path the content search would refuse to read. OCR sidecars are excluded from name matching (a sidecar's name repeats the name of the file it belongs to, so every scanned document would return twice) and continue to take part in the content search, which is where their text is the point.

  Cost is one directory walk per query with no `stat` per file: the glob and substring work happen on strings, and the expensive guards run only on the handful of paths that actually match. Measured against the 5,917-note reference vault: **35ms**, against ~207ms for a full-vault ripgrep content search. A `path_prefix` query only walks that subtree. The first implementation cost 77ms because it built a relative path for every file merely to test a substring; the directory prefix is now computed once per directory and the full path only for a hit.

### Note
The idea comes from upstream PR #76, the implementation does not. That PR is built on the pre-fork search: it re-walks with `rglob` without this fork's symlink, allowlist and hardlink guards, does not know about `VAULT_INCLUDED_ROOTS`, and spends the name budget out of `max_results`.

## [v0.11.0] - 2026-09-08

### Added
- **`vault_create_note`: a write path that cannot overwrite.** `vault_write` replaces whatever is at the path, which is right for an operator editing their own vault and wrong for an unattended client filing notes on a schedule -- there, a retry after a dropped response, or two workers choosing the same filename, must not cost an existing note. The new tool adds a note or refuses, and never modifies one that exists.

  The creation is `write_bytes_atomic(overwrite=False)`, so the name is claimed by `os.link` rather than by an `exists()` check in front of `os.replace`; two concurrent callers cannot both succeed. The note is read back and compared byte-for-byte before `created: true` is returned, so a caller that sees success knows what is on disk. Parent folders are never created: the path policy says which notes may exist, not which folders may appear.

  What a client may file is described by configuration, not by code, because "which paths are eligible and what must a note contain" is a property of one vault: `VAULT_CREATE_NOTE_PATH_PATTERN` (regex, and the switch -- unset means the tool answers `create_note_disabled`), `VAULT_CREATE_NOTE_REQUIRED_FRONTMATTER` (JSON `{field: regex}`, or `true` to require a field without constraining its value -- the only way to require a list field such as `tags`, since a list has no single string form to match), `VAULT_CREATE_NOTE_ALLOWED_FRONTMATTER` (field allowlist), `VAULT_CREATE_NOTE_ID_FIELD` (id must equal the filename stem), `VAULT_CREATE_NOTE_REQUIRE_BODY_SECTION`, `VAULT_CREATE_NOTE_MAX_BYTES` (default 16000). An unconfigured policy refuses rather than permits.

  Frontmatter is parsed with `frontmatter_io.loads`, which already fails closed on malformed YAML, rather than by splitting lines. Errors carry stable `error_code` values (`note_exists`, `path_not_allowed`, `frontmatter_value_rejected`, `id_path_mismatch`, `invalid_policy`, ...) instead of one opaque message, and a rejected value is never echoed back -- the message names the field, because the value is caller data. The tool is registered in `MUTATION_OPERATIONS`, so it audits and snapshots like every other write. See [docs/create-note.md](docs/create-note.md).

### Scope
- The tool constrains the *shape* of what a client may file, not its identity. Every tool still runs under the same bearer token, so a client holding it can call `vault_write` and overwrite anything. This is a guard against a misbehaving client, not a privilege boundary; per-client tokens with per-tool scopes remain unbuilt and are noted as such in `docs/security.md` and `docs/create-note.md`.

### Tests
- 31 new cases in `tests/test_create_note.py`. The guarantee tests assert on the bytes left on disk, not only on the returned payload: an occupied path is unchanged after a refusal, a retry after a lost response creates no duplicate, and two barrier-synchronised threads racing for one name yield exactly one creation with the winner's content intact. Verified to have teeth by mutating `write_bytes_atomic` back to check-then-write -- all three guarantee tests fail against that mutant. One test pins the interaction between the two v0.10.0 features that meet here: the exclusive create goes through `os.link`, and `read_file` refuses `st_nlink > 1`, so a leftover temporary link would make a freshly created note unreadable. Full suite: 492 passed, 3 skipped.

## [v0.10.0] - 2026-09-02

### Security
- **Hardlink escape closed (upstream issue #53).** A hardlink inside the vault pointing at a file outside it is a real directory entry: there is nothing to follow, so path containment cannot see it and the file reads as an ordinary note. Verified present in this fork before the fix -- `vault_read` returned the content of a file outside the vault.

  Now refused in `read_file` *before* the PDF/image dispatch, so a hardlinked scan cannot be handed to the OCR command either; skipped in the Python search backend; skipped when attaching a frontmatter excerpt to a search hit. Fail closed, matching the frontmatter and OAuth paths.

  Legitimate in-vault hardlinks are unsupported as a result. Nothing in this server creates one -- the write tools write files, imports copy, Obsidian Sync does not make links -- and the reference vault contains none.

  Exploiting it requires write access to the vault filesystem, which on a single-user install is the same account that may read everything anyway. It is fixed because a fail-open hole in an otherwise fail-closed policy is worth closing regardless of today's blast radius.

### Fixed
- **Slow reads no longer stall the server.** The MCP SDK calls a synchronous tool body directly inside the request coroutine (`func_metadata.call_fn_with_arg_validation`: `return fn(**arguments)`), so a slow tool stops the process answering anything. Measured: one three-page scanned PDF ran OCR for 24s and `/health` timed out four times in a row. The 2026-08-28 outage had the same shape, with back-to-back full-vault searches blocking `/health` for ~25s; installing ripgrep made that fast but never made it non-blocking.

  `vault_read`, `vault_batch_read`, `vault_search`, `vault_semantic_search` and the two analytics tools now run in a worker thread. Writes deliberately stay on the event loop: running them there serialises them, and that accidental serialisation is a real safety property for concurrent edits to one file. Context propagates into the worker thread, so the rate-limit principal and request metadata survive the hop -- verified, not assumed, and pinned by a test.

  These six registered tools are coroutines now. Embedders calling them directly must await them; the implementations in `tools/*` remain synchronous.

- **Non-UTF-8 match lines are no longer dropped** (upstream #39). ripgrep sends base64 `bytes` instead of `text` for a line that is not valid UTF-8; the parser skipped the event, so a hit ripgrep had found simply did not appear in the results. Decoded lossily now, keeping its place in the context window.

- **Line counting agrees between the two search backends** (upstream #39). `str.splitlines()` also breaks on NEL, LINE and PARAGRAPH SEPARATOR, vertical tab and form feed, so a note containing any of them made the Python backend report a different `line_number` than ripgrep for the same match -- and the caller cannot tell which backend answered. Both now count on `\n` only, and the Python path reads bytes rather than text to avoid universal-newline translation.

### Note
The re-read design that upstream #39 builds on -- dropping `--context` and re-reading each matched file -- is deliberately not adopted. Taking context from ripgrep's own events needs no re-read, and therefore has no TOCTOU surface to harden with `openat`/`O_NOFOLLOW`. Only the three findings above were taken from it.

## [v0.9.0] - 2026-09-02

Closes the read side of the binary asymmetry. Everything could get *into* the vault -- `vault_write_binary`, `vault_import_file`, `vault_import_url`, `vault_request_upload_url` -- and only PDF text could get back out. Three real cases had been blocked by that over three months: an xlsx application register that could not be inspected, a vault PDF that could not be forwarded as a mail attachment, and a webinar note consisting of 25 embedded PNGs plus 60 words of text, which an agent sees as empty.

### Added
- **`vault_request_download_url` plus signed single-use `GET /download/{id}`.** The counterpart to `vault_request_upload_url`, and deliberately format-agnostic: it moves bytes out of band instead of through the model context, which is what all three blocked cases actually needed.

  Returns `url`, `filename`, `mime_type`, `size`, `sha256`, `expires_at`. The contract is in what it refuses:
  - **One `GET` per URL.** A second answers `410`, distinct from `404` for unknown or expired, so a failed transfer can be diagnosed.
  - **`HEAD` and `Range` do not consume the token.** A client that checks the size first, or resumes a partial transfer, must not destroy the transfer it is preparing. An unsatisfiable range answers `416`, not `400` -- clients retry those two differently.
  - **Redemption re-validates the path policy** instead of trusting the signed record, so a token cannot outlive the rule that allowed it.
  - **Refuses to serve changed bytes** (`409`) rather than deliver content that does not match the promised digest.
  - Default TTL 300s (`VAULT_DOWNLOAD_URL_TTL_SECONDS`), capped by `VAULT_DOWNLOAD_URL_MAX_TTL_SECONDS`.

  `/download/` is auth-exempt exactly as `/upload/` is: the signed URL is the credential, which is the point of handing a plain URL to something that cannot speak MCP. The HMAC covers path, size, digest and expiry; an altered `expires` fails with `403`. Responses carry `Cache-Control: no-store`, because a cached copy would be a read the server never sees and the audit log never records.

- **Image OCR sidecars** for `.png`, `.jpg`, `.jpeg`, `.webp`, reusing the PDF sidecar machinery from v0.6.10 unchanged: same cache validation, same lock, same `ocr_tool_unavailable` / `ocr_timeout` / `ocr_failed` error codes, same sidecar visibility rules. `vault_read` on an image returns the OCR text with `metadata.type = "image"` plus width and height.

  Off by default (`VAULT_IMAGE_OCR_ENABLED=false`); with it off, `vault_read` rejects images exactly as before, so enabling the feature is the only thing that changes behaviour. Image dimensions are read from the file header rather than by adding an image library -- two integers should not cost a dependency.

  The lasting benefit is not the agent read. The sidecar is a real file in the vault, so `vault_search` finds text inside screenshots from then on, independent of any session.

### Note
`_run_image_ocr` is a sibling of `_run_pdf_ocr` rather than a shared generalisation. The PDF path is load-bearing and was explicitly out of scope for this change; folding the two together is worth doing once both have run in production for a while.

## [v0.8.23] - 2026-08-29

### Fixed
- **`vault_search` honours `context_lines` on the ripgrep path.** The ripgrep backend passed `--context=N` to `rg` and then threw the answer away: the parser read `match` events and dropped every `context` event, so `match_context` held the bare matching line. The Python fallback meanwhile returned the full `lines[i - N : i + N + 1]` block. Same tool, same arguments, two different answers depending on whether `rg` happened to be installed on the host -- invisible in review, because each backend looks correct on its own.

  Found in production, not by reading code. Ripgrep was installed on the reference server on 2026-08-29 to fix a latency problem: without it a full-vault query falls back to a Python scan over 5,499 files and takes **8.7 s**, long enough to block the server's event loop so that `/health` stops answering and the uptime monitor reports the server down. With `rg` the same query takes **0.207 s**, a factor of 42. In the same moment, every search result silently lost its surrounding lines.

  The parser now collects the lines ripgrep emits per file first and cuts each match's window out of them afterwards. Assembling while streaming is not possible: a match's *trailing* context arrives after its `match` event. Absent neighbours at the start or end of a file are skipped rather than padded, which is what `_search_python` does. Binary hits carry `{"bytes": ...}` and no line number and are now skipped instead of raising `KeyError`. The unused `current_match` local, leftover of a context assembly that was never built, is gone.

  Pinned by `tests/test_search_context.py`, including a parity test that runs the real ripgrep and the real Python scan over the same vault and compares the full payload; it skips where `rg` is absent.

## [v0.8.22] - 2026-08-04

### Added
- **`fields` projection for `vault_search_frontmatter`.** Returns only the named frontmatter keys per hit instead of the whole block. A task file in the reference vault carries 700-900 characters of frontmatter; a briefing pass that needs `status`, `due` and `defer` previously paid for all of it on every one of ~100 hits. This is the replacement for the server-side projection that `vault_dataview_query` provided until Local REST API dropped Dataview (removed in v0.8.21) -- but it lands where the reads actually happen: `vault_search_frontmatter` was called 635 times in the 30 days before the change, `vault_dataview_query` 9 times.

  Deliberate semantics, each pinned by a test:
  - **Projection never narrows matching.** It is applied after the index query, so a filter may use a field the caller does not request back.
  - **Missing keys are omitted, not returned as `null`** -- "not set" stays distinguishable from "set to nothing".
  - **An empty list means no projection, not "drop all"** -- silently returning empty frontmatter would be indistinguishable from data loss.
  - `path` and `title` live outside the frontmatter block and always survive.

  Purely additive: omitting `fields` returns the full frontmatter exactly as before.

## [v0.8.21] - 2026-08-03

### Removed
- **`vault_dataview_query` is gone.** It ran Dataview DQL through Obsidian Local REST API using the `application/vnd.olrapi.dataview.dql+txt` content type. Local REST API **4.0 removed its Dataview dependency**, and with it that content type -- every DQL request has since answered `HTTP 400 / errorCode 40012` ("Unknown or invalid Content-Type"). Measured against the installed plugin, not inferred: `jsonlogic+json` returns `40015` (content type known, body rejected) while the DQL type returns `40012` (content type unknown), the string `vnd.olrapi.dataview.dql+txt` no longer appears anywhere in the plugin bundle, and its OpenAPI spec lists only JsonLogic for `POST /search/`.

  There is no successor: JsonLogic filters notes but returns whole `NoteJson` objects rather than projected columns, which is precisely what the tool existed to avoid. Pinning the plugin to a pre-4.0 release was rejected because the path-traversal fix (advisory `GHSA-62gx-5q78-wrvx`) only landed in 4.1.3 -- downgrading would trade a convenience feature for an unpatched vulnerability. Field projection belongs in this server, which reads the vault from disk and keeps its own frontmatter index.

  Removed with it: `VaultDataviewQueryInput`, `VAULT_DATAVIEW_TIMEOUT`, the `dataview_unavailable` / `dataview_query_failed` error codes and the four mock-based tests. `obsidian_rest.py` stays -- `/health` still reports Local REST API reachability, and the Templater bridge is unaffected.

### Fixed
- **`path_prefix` no longer produces phantom broken links in analytics.** `_load_posts` built the wikilink index from `path_prefix` instead of the whole vault, so `path_prefix` silently scoped which files were *resolvable* rather than only which were *checked*. A perfectly valid link from `15_Tasks/` to `70_Privat/` was reported as `missing_target` -- the narrower the prefix, the more false positives, which made the parameter actively misleading rather than merely limited. Against a real vault this inflated one scoped run to over 3.000 phantom findings. Checking scope is unchanged; only resolution now spans the full vault. Covered by the new `tests/test_analytics.py`, which also pins that genuinely dangling links are still reported and that the prefix still limits which files get checked.

### Note on test coverage
- Neither gap had a test. The Dataview path was covered only by mocks that asserted the server sent the content type it always sent -- they stayed green while the feature was dead for eight weeks, because nothing exercised the real endpoint. Analytics had no test file at all (only a stale `.pyc` from a deleted one). The lesson kept: a mock that asserts your own outgoing request proves nothing about the other side of the boundary.

## [v0.8.20] - 2026-08-02

### Security
- **Ripgrep argument injection closed in `vault_search` (upstream #51).** The search query was appended as the final positional argument, so a query beginning with `-` was parsed by ripgrep as an option. Notably `--pre=<cmd>` makes ripgrep execute an arbitrary program once per searched file -- remote code execution as the server user, reachable by anyone who can call `vault_search`. The pattern is now passed via `-e <query>` and the search path is shielded behind a `--` option terminator, so a leading-dash query is always treated as a literal search pattern. No API change.

### Changed
- **Frontmatter parsing hardened and now fails closed (upstream #42).** `frontmatter_io.loads` previously returned `({}, content)` on malformed or unterminated frontmatter, so a `merge_frontmatter` write could silently drop a note's existing frontmatter. It now:
  - raises `ruamel.yaml.YAMLError` on malformed YAML or an unterminated block (an opening `---` with no closing fence), letting merge callers decide instead of losing data. All in-tree callers already treat a parse failure as "leave the file as-is";
  - uses strict, line-based fence detection -- a fence is exactly `---` on its own line (trailing whitespace tolerated), so a Markdown thematic break (`----`), an indented `---`, or `--- text` is no longer mistaken for a delimiter;
  - strips a leading UTF-8 BOM before fence detection, so a BOM-prefixed note is no longer seen as frontmatter-less;
  - builds a fresh `YAML()` per call, since ruamel is not reentrant and FastMCP runs sync tools in a threadpool.

## [v0.8.19] - 2026-08-02

### Fixed
- **Broken-wikilink analytics no longer false-positives on block anchors.** `_split_wikilink_target` stripped the display alias (`|`) and section anchor (`#`) but not the block anchor (`^`), so a valid link like `[[Note^block-id]]` was looked up as a note literally named `Note^block-id`, not found, and wrongly reported under `broken_wikilinks` / `missing_target`. It now also strips `^…`; a same-note anchor-only link (`[[^block-id]]`, `[[#heading]]`) collapses to an empty target and is treated as OK. Links to genuinely missing notes are still flagged. (Section-anchor targets are still validated at note level only — a link to an existing note with a non-existent heading remains a false negative, tracked separately.)

## [v0.8.18] - 2026-08-02

### Added
- **Multi-year cadence for absolute recurring templates.** Two optional template fields let an absolute anchor fire less often than yearly: `recurrence_year_cycle` (run every N years, default `1` = yearly) and `recurrence_year_base` (a reference year the cadence lands on). A year materializes only when `(year - recurrence_year_base) % recurrence_year_cycle == 0`; off years yield no instance. `recurrence_year_cycle` > 1 without a valid `recurrence_year_base` warns and falls back to yearly rather than guess the phase. Period keys stay year-stamped, so idempotency is unchanged. Purely additive — every existing template (which omits the fields) keeps its yearly behaviour. Relative-mode logic is untouched.

## [v0.8.17] - 2026-07-31

### Added
- **Run observability for `recurring_materialize`** — so a failed run surfaces where the operator looks instead of only in the server log (materialization is often unattended, driven by the internal interval loop or a timer). Two opt-in, vault-relative outputs, both off by default:
  - **`VAULT_RECURRING_ALERT_PATH`** — a **self-clearing alert task**. Written (`status: next`, `focus_date: today`) with the failing templates when a run has errors, so it shows up in task views / the morning briefing; automatically **deleted** on the next clean run. A marker (`source: recurring-materialize`) guards the delete so a note the operator put at that path is never removed.
  - **`VAULT_RECURRING_REPORT_PATH`** — a **run-report note** (`type: recurring-run-report`) overwritten every run with the counts and any errors/warnings, as a durable last-run record for a Base / weekly view.
  Both writes are failure-isolated: an observability error never rolls back a materialization run. `dry_run` writes neither.

## [v0.8.16] - 2026-07-31

### Fixed
- **Recurring instance body now leads with the `# {title}` H1 and a blank line after the frontmatter**, per the Tasks-Schema v0.8 body convention. v0.8.15 emitted the body starting directly with `## Next Action`, missing the top-level heading and the separating blank line. Cosmetic only — no effect on Bases or the briefing. The `body_template` full-override path is unchanged.

## [v0.8.15] - 2026-07-30

### Fixed
- **Recurring instances are now schema-complete tasks, not invisible fragments.** `recurring_materialize` wrote instances without `title`, `status`, `updated` or a body, so they satisfied no Base and never surfaced in Next, WV or the morning briefing — they ran silently (14 such instances observed on prod, four overdue including a quarterly governance item). Step 5 of the algorithm now always stamps `title` (from the template's `instance_title` format string, else its `title` verbatim), `status` (default `next`, configurable via the new `VAULT_RECURRING_INSTANCE_STATUS`, overridable per-template via `frontmatter_to_inherit`) and `updated` (the generation date, never the template date). The body gets a canonical `## Next Action` (copied from the template's `## Next Action (Template)` section, or the optional `body_action` field, else the title as a placeholder plus a warning), an empty `## Verlauf`, and a `## Bezug` link to the master template. An instance that still cannot resolve a title fails closed into the tool's `errors` instead of being written. `dry_run` now returns the planned frontmatter for schema checks without writing. Existing `instance_title` / `body_template` / `frontmatter_to_inherit` behaviour is unchanged. No migration needed (only future creation is corrected).

### Added
- **`VAULT_RECURRING_INSTANCE_STATUS`** (default `next`) — the status stamped onto freshly materialized recurring instances.

## [v0.8.14] - 2026-06-18

### Security
- **`image/svg+xml` removed from the default binary allowlist.** SVG is the one entry that is not inert: it can carry `<script>`/`onload`. Because `_validate_binary_target` gates only on the declared `media_type` + extension and never sniffs bytes, allowing it was an arbitrary-active-content write into a vault that may be synced or rendered in a preview surface. This hardens all three binary entry points (`vault_write_binary`, `vault_import_url`, `vault_import_file`). PNG/JPEG/WEBP/GIF/PDF (all inert) remain; SVG can be re-enabled deliberately via `VAULT_EXTRA_BINARY_MEDIA_TYPES_JSON`. Surfaced by the upstream review of mleitnercom's `vault_write_binary` PR (jimprosser/obsidian-web-mcp#61).

### Fixed
- **`write_bytes_atomic` no-clobber is now atomic.** With `overwrite=False` it used `exists()`-then-`os.replace`, a check-then-write race that could still clobber a file created in between. It now uses `os.link`, which fails atomically if the target exists. (jimprosser/obsidian-web-mcp#61 review)
- **Vault analytics no longer reads whole files unbounded.** `analytics._load_posts` pulled every markdown file fully into memory; one pathological multi-hundred-MB note (or a very large vault) could spike memory on the tunnel-reachable server. It now reads at most `MAX_CONTENT_SIZE` (1 MB) per file (top-of-file frontmatter still parses) and drops the per-post duplicate `text`/`name` fields that nothing consumed. (jimprosser/obsidian-web-mcp#59 review)

### Notes
- All three were found by Jim's upstream review of the analogous contributions; this release backports the same hardening to the fork's live, tunnel-exposed deployment.

## [v0.8.13] - 2026-06-16

### Security
- **`vault_import_url` is now SSRF-hardened.** The previous guard resolved the hostname and checked the IP, then handed the URL to `urlopen` — defeatable two ways, both now closed:
  - **DNS rebinding / TOCTOU.** The validator and `urlopen` resolved the name independently, so a malicious DNS could return a public IP to the check and a private IP (e.g. `169.254.169.254`, loopback) to the connect. The new `url_fetch.fetch_url` resolves **once** and pins the connection to the validated IP, preserving the original `Host` header and TLS SNI/certificate hostname.
  - **Redirects.** `urlopen` auto-followed `30x` and only the first URL was validated, so a public URL could redirect to an internal one. Redirects are no longer auto-followed; **every hop is re-validated and re-pinned** against a hop budget (`VAULT_IMPORT_URL_MAX_REDIRECTS`, default 5).
  - Defense in depth: public-IP-only by default (`is_global`, IPv4-mapped IPv6 unwrapped so `::ffff:169.254.169.254` cannot smuggle a target), scheme allowlist, and a port allowlist (`VAULT_IMPORT_URL_ALLOWED_PORTS`, default `80,443`). `VAULT_IMPORT_URL_ALLOW_PRIVATE=true` remains the explicit opt-in for trusted single-user deployments.
- New module `obsidian_vault_mcp/url_fetch.py` holds the hardened fetcher; it is mirrored by the `obsidian-vault-mcp-ext` ImportExtension so the two stay in sync.

### Tests
- `tests/test_url_fetch.py`: rebinding-closed (resolve once + pin), redirect-to-metadata rejected, redirect-budget, IP classification, scheme/port guards, size cap. Existing `vault_import_url` tests now stub the `fetch_url` seam.

## [v0.8.12] - 2026-06-15

### Changed
- **Serialization converged onto upstream's module (#9).** Added `serialization.py` (byte-identical to `jimprosser/obsidian-web-mcp`'s) and routed `vault_json_dumps` through it. Tool responses now use compact separators like upstream (`{"a":1}` rather than `{"a": 1}`) — token-efficient and semantically identical JSON; the date/datetime encoder and the non-UTF-8/surrogate fallback are unchanged. `vault_json_dumps` remains a thin alias; the canonical name is `serialization.dumps`. This is the keystone for the planned re-platform: shared primitives now match upstream, so feature modules become portable onto stock `upstream/main`.

## [v0.8.11] - 2026-06-14

### Security
- **Audit log rejected inside the vault (fail-closed).** If `VAULT_AUDIT_LOG_PATH` resolves inside `VAULT_PATH`, the server now refuses to start: a same-vault log is reachable by the vault tools (`vault_write`/`vault_delete`), which would let an authenticated caller tamper with or delete the trail. Backported from the upstream review of jimprosser/obsidian-web-mcp#56.

### Fixed
- **Batch mutations record correct per-file status.** `vault_batch_frontmatter_update` and `vault_batch_replace` now emit **one audit record per file** with that file's own `operation_status` and real before/after size+checksum. Previously a batch with per-file failures was logged as a single `success` and the list `target_path` produced null snapshots. (jimprosser/obsidian-web-mcp#56)
- **`vault_edit(dry_run=true)` is no longer recorded as a mutation** (it writes nothing).

### Tests
- `tests/test_audit_hardening.py`: in-vault rejection, per-file batch status (frontmatter + replace), dry-run skip, and an HTTP-level test that the bearer middleware propagates the principal to the sync tool layer (the path the audit's `token_id_hash` depends on).

## [v0.8.10] - 2026-06-14

### Changed
- **Push-heartbeat hardened (inbound from upstream jimprosser/obsidian-web-mcp#45).** The optional `VAULT_MCP_HEARTBEAT_URL` ping now refuses to follow redirects (a redirect could leak the capability URL to another host), reads at most 1 KB of the response, validates its configuration fail-closed at startup (`validate_heartbeat()` rejects a non-`http(s)` URL or a non-positive interval, so a typo cannot boot a server that silently never pings), and no longer stores or logs the raw exception on failure (it could contain the secret URL). The richer `/health` heartbeat state is unchanged.

### Tests
- `tests/test_heartbeat_hardening.py` (10 cases): `validate_heartbeat` enabled/disabled, bad URL scheme/host, non-positive interval, error messages never echo the capability URL, and the no-redirect handler.

### Notes
- Upstream's configurable mount path (jimprosser/obsidian-web-mcp#43, `VAULT_MCP_PATH`) was evaluated and intentionally **not** adopted: this fork serves MCP at `/` through its own compatibility middleware + root probe, so there is no mount-path knob to make configurable and nothing for a path validator to guard.

## [v0.8.9] - 2026-06-13

### Fixed
- `VAULT_MCP_ALLOWED_HOSTS` now **appends** to the always-present loopback defaults instead of replacing the list. Previously, setting the env var without re-listing `127.0.0.1:*`/`localhost:*`/`[::1]:*` dropped loopback (a lockout footgun). New `effective_allowed_hosts()` composes loopback + operator hosts, de-duplicated. Matches upstream's append semantics (jimprosser/obsidian-web-mcp#34).

### Docs
- README: added a "Relationship to upstream" section describing the cooperative fork model — generic capabilities are offered back upstream, config/tool conventions are kept aligned (`VAULT_MCP_*`, `vault_edit`), and the fork stays the daily driver with a fork-specific workflow layer.

## [v0.8.8] - 2026-06-13

### Added
- **`vault_edit` tool — upstream-compatible edit contract.** Applies an ordered list of exact text replacements to a file in one call: each `old_text` must match exactly once, edits apply in order, and `dry_run=true` returns a unified diff without writing. Accepts `old_str`/`new_str` as aliases for `old_text`/`new_text`. Writes go through the verified atomic path; the tool is audited as a mutation. Convergence toward upstream's `vault_edit` so the same edit shape works across fork and upstream; the existing `vault_str_replace` / `vault_patch` / `vault_batch_replace` tools are unchanged.

### Tests
- `tests/test_vault_edit.py` (10 cases): dry-run preview without writing, single/multiple ordered edits, `old_str`/`new_str` aliases, exactly-once enforcement (0 and >1 matches leave the file untouched), `old_text`+`old_str` conflict, missing file, model validation (empty edits / empty `old_text`), and the server wiring seam.

## [v0.8.7] - 2026-06-13

### Changed
- **Server/transport env vars converged to upstream's `VAULT_MCP_*` names**, to lower the friction of pulling future upstream changes back into this fork. Canonical names now: `VAULT_MCP_ALLOWED_HOSTS`, `VAULT_MCP_FORWARDED_ALLOW_IPS`, `VAULT_MCP_PUBLIC_URL`. The previous names (`VAULT_ALLOWED_HOSTS`, `VAULT_TRUSTED_PROXY_IPS`, `VAULT_PUBLIC_BASE_URL`) keep working as **deprecated aliases** and emit a one-line warning, so existing systemd units / `.env` files are not broken. OAuth (`VAULT_OAUTH_AUTH_*`) is intentionally left unchanged — the fork's auth design differs from upstream's.
- Added `VAULT_MCP_HOST` (default `0.0.0.0`, preserving current bind behavior) so the listen host is configurable and named like upstream, instead of hard-coding `0.0.0.0` in `server.py`.

### Tests
- `tests/test_config_aliases.py`: canonical name wins, deprecated alias is honored with a warning, default applies when neither is set (scalar and CSV variants).

## [v0.8.6] - 2026-06-11

### Fixed
- **Non-UTF-8 filenames no longer break whole tool responses (#14, regression from v0.8.5).** After v0.8.5 switched `vault_json_dumps` to `ensure_ascii=False`, a file whose on-disk name is not valid UTF-8 (a lone surrogate via `surrogateescape`) was emitted verbatim and the MCP transport then failed to UTF-8 encode the entire response, taking neighbouring valid notes down with it. `vault_json_dumps` now verifies UTF-8 encodability and falls back to escaped output for that one response only, preserving the v0.8.5 token savings for every valid-UTF-8 vault. Mirrors the second half of upstream jimprosser/obsidian-web-mcp#38.
- **`vault_str_replace` / `vault_batch_replace` no longer corrupt files on an empty `old_str` with `replace_all=True` (#13).** `str.count("")` returns `len+1` (never 0) and `str.replace("", new)` interleaves `new` between every character, slipping past the not-found and uniqueness guards; the atomic-write read-back did not catch it. `_replace_in_content` now rejects an empty `old_str` up front.

### Tests
- `tests/test_json_utf8.py`: a lone-surrogate payload stays UTF-8 encodable and round-trips.
- `tests/test_replace_guards.py`: empty `old_str` (and a missing `old_str` key in batch) is rejected and leaves the file untouched.

## [v0.8.5] - 2026-06-11

### Fixed
- Tool responses now emit non-ASCII text as UTF-8 instead of `\uXXXX` escape sequences. `vault_json_dumps` defaulted to `ensure_ascii=True` (the stdlib `json.dumps` default), which inflated token counts for non-ASCII vaults and broke verbatim round-trips of non-ASCII paths. It now defaults `ensure_ascii=False`; callers can still override it for ASCII-only on-disk state. Mirrors the upstream fix in jimprosser/obsidian-web-mcp#38 / issue #49.

### Tests
- `tests/test_json_utf8.py`: non-ASCII emitted verbatim (no `\u` escapes), `ensure_ascii=True` override still works, date-encoder still applied.

## [v0.8.4] - 2026-06-11

### Security
- `/oauth/authorize` now **fails closed** when no login credentials are configured. Previously, with `VAULT_OAUTH_AUTH_USERNAME`/`VAULT_OAUTH_AUTH_PASSWORD` unset, the endpoint auto-approved and issued an authorization code to any caller, who could then exchange it for the vault bearer token. The endpoint now returns `503 server_error` in that state.
- New `VAULT_OAUTH_ALLOW_NO_AUTH` env var (default `false`) is the explicit, intentionally insecure opt-in that restores unauthenticated auto-approval for local/dev use. Production deployments should leave it unset and configure login credentials instead.
- Mirrors the upstream GHSA-hwhg-mrjc-8g43 remediation (this fork already fixed the `/oauth/token` PKCE/client-identity and `/oauth/register` secret-leak issues in v0.7.3 and v0.6.x).

### Tests
- 3 new cases in `tests/test_oauth_hardening.py`: fail-closed without credentials (503), explicit opt-in restores auto-approval (302), and login form is shown when credentials are configured. The fixture now opts into auto-approval explicitly so the client-auth/PKCE cases stay focused.

## [v0.8.3] - 2026-05-31

### Changed
- **Bootstrap baseline for absolute templates uses the template's `created` date** when `last_run` is absent. An anchor fires when its trigger is on or after `created` and on or before `as_of`. Pre-v0.8.3 behavior would silently `skipped: not_due` even at the anchor moment itself, losing a full period for templates installed before their first anchor (e.g. quarterly templates installed mid-quarter would miss the next quarter end and only fire the one after that).
- Anchors strictly before `created` still `skipped: not_due` — no retroactive backfill of pre-template history. Anchors strictly after `as_of` likewise `skipped: not_due`. The change only opens the bootstrap window between those two endpoints.

### Invariant
- `last_run` remains tool-managed only. To shift the bootstrap baseline, hand-edit `created` (not `last_run`).

### Docs
- `docs/recurring.md` "Bootstrap behavior" section rewritten for the new absolute path; the Q2-UVA example illustrates the typical use case.

### Tests
- 4 new cases for the bootstrap-with-created paths: trigger ON `as_of` fires, trigger before `created` is `not_due`, trigger after `as_of` is `not_due`, no anchor in window is `not_due`. The previous "always not_due without last_run" test is rewritten to require `created` to also be absent.
- 49 recurring cases total, 280 in the full suite, zero regressions.

## [v0.8.2] - 2026-05-31

### Changed
- **Canonical template schema aligned with Tasks-Schema v0.7+**:
  - `target_folder` (formerly `instance_folder`) is the canonical key for the instance directory. `instance_folder` is kept as a legacy alias and emits a warning when used.
  - `frontmatter_to_inherit` accepts the dict form `{key: value}` (canonical, DRY: values live once in the inheritance map). The previous list form `[key1, key2]` (which read values from top-level template frontmatter) remains as a legacy alias and emits a warning when used.
  - When both canonical and legacy keys are present on the same template, the canonical form wins and a warning is recorded.
- Tool response now includes a `warnings` field aggregating per-template schema-shape advisories so misconfiguration surfaces in the response rather than failing silently. Empty inheritance configuration that resolves to zero fields also produces a warning.

### Docs
- `docs/recurring.md` updated to use the canonical schema in the worked example and to document the alias / conflict / silent-failure-prevention behavior.

### Tests
- 5 new test cases covering: `instance_folder` legacy alias warning; `target_folder` precedence when both keys are set; `frontmatter_to_inherit` list form warning; list form with no matching keys → "nothing inherited" warning; invalid type (string) → type warning.
- All 46 recurring test cases green (277 total in the full suite).

## [v0.8.1] - 2026-05-31

### Changed
- **Bootstrap semantics for fresh templates** are now mode-aware:
  - **Absolute** templates without `last_run` no longer backfill the most recent already-triggered period. They report `skipped: not_due` instead. Rationale: a freshly installed quarterly template should not retroactively claim that historical periods are open inbox items — those are typically already handled elsewhere. The first real firing happens once `last_run` exists.
  - **Relative** templates without any baseline (no done instance, no `last_run`) now bootstrap immediately with `trigger_date = today` and `period_key = today.isoformat()`. Rationale: relative templates are self-driven cadences; the previous `skipped: no_baseline_for_relative` behavior meant the template would never fire on its own.
- Updated `docs/recurring.md` with a dedicated **Bootstrap behavior** section so the two paths are explicit per mode.

### Tests
- Test suite restructured around the new semantics: existing absolute fixtures now include explicit `last_run` baselines; new tests cover the conservative absolute path (`not_due` for both past and future anchors) and the relative bootstrap path (instance + idempotency on second same-day call). All 41 recurring tests green (272 total).

## [v0.8.0] - 2026-05-25

### Added
- New MCP tool `recurring_materialize` that turns `recurring-template` notes into concrete task instances. Supports absolute anchors (`month_end`, `month_start`, `quarter_end_plus_Nd`, `fixed-MM-DD`, `T-N-before-MM-DD`) and relative intervals (`Nd`, `Nm`). Strictly idempotent on `(recurrence_template, recurrence_period)` via the frontmatter index.
- Optional internal scheduler: when `VAULT_RECURRING_INTERVAL > 0`, the server lifespan runs `recurring_materialize` on a cadence with crash-isolated error handling.
- New `vault-recurring` CLI entry point for systemd-timer setups (`vault-recurring run [--dry-run] [--template-id ID] [--as-of YYYY-MM-DD] [--no-index]`).
- Five new env vars: `VAULT_RECURRING_ENABLED`, `VAULT_RECURRING_TEMPLATES_FOLDER`, `VAULT_RECURRING_INTERVAL`, `VAULT_RECURRING_DONE_STATUS`, `VAULT_RECURRING_CATCHUP_MODE` (values `next` / `all`).

### Tests
- 38 new test cases in `tests/test_recurring.py` covering anchor / interval parsing, idempotency, catch-up modes, dry-run, inactive templates, disabled feature flag, and the relative-no-baseline path.

### Docs
- New `docs/recurring.md` with template schema, anchor reference, catch-up behavior, and a systemd timer example.

## [v0.7.3] - 2026-05-24

### Security
- PKCE (S256) is now mandatory for all OAuth authorize requests, not just public clients. Confidential clients (`client_secret_post`) must also present a `code_challenge`.
- The `authorization_code` grant strictly validates `client_id` and `client_secret` before touching the auth code or running PKCE verification. The previous "PKCE substitutes for client_secret" path is removed.
- Verified that the startup fallback to an unauthenticated `mcp.run()` is gone (was already removed in an earlier release; this release adds regression tests).
- Added `MCP-Protocol-Version: 2025-06-18` probe response on `GET`/`HEAD /` if not already present.

### Tests
- New `tests/test_oauth_hardening.py` with 13 regression cases covering every accept/reject path of the OAuth flow.

### References
- Aligned with [jjsmackay/obsidian-web-mcp](https://github.com/jjsmackay/obsidian-web-mcp) commits `a9084d5`, `a525d64`.

## [v0.7.2] - 2026-05-24

### Changed
- Raise the `vault_search_frontmatter` limit to 500 via a frontmatter-specific safety cap while keeping regular text search capped separately.
- Add `offset`, `total_matches`, `returned`, and `next_offset` metadata so large frontmatter result sets can be paged without silent cuts.
- Add a frontmatter response byte budget that sets `truncated=true` and `truncated_by_response_size=true` when a response is shortened for token safety.

### Tests
- Add synthetic 200+ frontmatter fixtures covering `max_results=200`, pagination, and response-size truncation.

## [v0.7.1] - 2026-05-24

### Fixed
- Restore the public `vault_str_replace` MCP contract to `path`, `old_string`, `new_string`, and `replace_all`, matching existing Claude and ChatGPT clients.
- Add regression coverage for documented `vault_str_replace` keyword calls and schema discovery.

## [v0.7.0] - 2026-05-15

### BREAKING CHANGES
- Removed `vault_upload_init`, `vault_upload_part`, `vault_upload_status`, `vault_upload_commit`, and `vault_upload_abort`. Migrate to `vault_request_upload_url` plus signed `POST /upload/{id}`.

### Changed
- Fully restructured the README around At a Glance, Application Scenarios, Capabilities, Plugin Bridge, Configuration, Security, and Audit.
- Updated binary upload guidance so the signed direct-upload flow is the only recommended large-file path.

### Added
- Added `docs/` guides for audit, OAuth, Plugin Bridge, configuration, security, and headless Linux/Proxmox deployment.

## [v0.6.10] - 2026-05-15

### Features
- Add persistent OCR sidecars for image-only PDFs: successful external OCR results are cached next to the source PDF as `*.pdf.ocr.txt` with source mtime and SHA-256 metadata.
- Add `VAULT_PDF_OCR_SIDECAR_ENABLED` and `VAULT_PDF_OCR_SIDECAR_SUFFIX` to control sidecar generation and naming.
- Add `include_ocr_sidecars` to `vault_list`; generated OCR sidecars stay hidden from default listings but remain available for search and explicit listing.

### Reliability / Operator UX
- Reuse valid OCR sidecars on later reads, avoiding repeated OCR process launches for unchanged scan PDFs.
- Invalidate OCR sidecars automatically when the source PDF mtime or first-64KB SHA-256 fingerprint changes.
- Guard concurrent first reads with a dotfile lock so only one OCR command runs per uncached PDF.
- Return stable OCR error codes (`ocr_tool_unavailable`, `ocr_timeout`, `ocr_failed`) without creating partial sidecars on failure.

### Docs / Tests
- Add regression coverage for sidecar validity checks, cache hits, invalidation, concurrency locking, disabled-sidecar behavior, OCR failure mapping, and listing visibility.
- Document v0.6.10 OCR sidecar smoke scope for live validation.

## [v0.6.9] - 2026-05-15

### Deprecated
- Deprecated `vault_upload_init`, `vault_upload_part`, `vault_upload_status`, `vault_upload_commit`, and `vault_upload_abort`. Use `vault_request_upload_url` plus signed `POST /upload/{id}` instead. Removal is planned for `v0.7.0`.

### Reliability / Operator UX
- Legacy upload tool responses now include `deprecated=true` and a client-visible migration warning while preserving existing functionality.
- Deprecated upload tool calls emit a server WARNING with the tool name and client family so operators can identify clients that still need migration.
- MCP tool descriptions are prefixed with `DEPRECATED - use vault_request_upload_url instead.` for schema discoverability.

## [v0.6.8] - 2026-05-15

### Features
- Complete the audit pipeline with post-write hook coupling: when both `VAULT_MCP_POST_WRITE_CMD` and `VAULT_AUDIT_LOG_PATH` are set, the hook receives the same JSONL audit record on stdin.
- Add opt-in read auditing via `VAULT_AUDIT_LOG_INCLUDE_READS=true` for read, list, search, semantic search, analytics, and Canvas read operations.
- Add Obsidian Canvas tools: `vault_canvas_read`, `vault_canvas_add_node`, and `vault_canvas_add_edge`.

### Reliability / Operator UX
- `/health` detailed output now reports audit status, including log path, last successful audit write, rolling 24h write-error count, rolling 24h bytes written, and whether read auditing is enabled.
- Audit health counters are process-local and reset on service restart; `/health` does not read the audit log from disk.
- Canvas writes preserve existing node/edge order and extra fields, generate collision-safe alphanumeric IDs when omitted, and write through the existing read-back verification path.
- Canvas write tools participate in mutation audit logging; `vault_canvas_read` participates in read audit only when `VAULT_AUDIT_LOG_INCLUDE_READS=true`.

### Docs / Tests
- Add regression coverage for hook stdin forwarding, hook failure non-rollback, read-audit opt-in/default-off behavior, audit health rolling counters, Canvas schema discoverability, and Canvas roundtrips.
- Document v0.6.8 smoke scope for Audit Pipeline and Canvas.

## [v0.6.7] - 2026-05-14

### Features
- Add `vault_template_list`, `vault_template_render`, and `vault_template_apply` for a strictly scoped server-side template flow.
- Add `vault_dataview_query` for Dataview TABLE DQL via Obsidian Local REST API.
- Add `VAULT_OBSIDIAN_REST_URL`, `VAULT_OBSIDIAN_REST_API_KEY`, `VAULT_OBSIDIAN_REST_VERIFY_TLS`, `VAULT_OBSIDIAN_REST_TIMEOUT`, `VAULT_TEMPLATER_FOLDER`, and `VAULT_DATAVIEW_TIMEOUT`.

### Reliability / Operator UX
- Template rendering is intentionally simple `{{ }}` variable substitution, not full Templater execution; Templater `<%` syntax fails closed with `error_code="template_render_unavailable"` and no write.
- `vault_template_apply` writes through the existing verified `vault_write` path and respects `overwrite=false` with `error_code="target_exists"`.
- `/health` now reports Local REST API configuration/reachability and warns when TLS verification is disabled for a non-loopback URL.
- Dataview script queries remain out of the schema; `query_type` is strictly `enum=["dql"]`.

### Docs / Tests
- Document the Local REST API configuration and the Simple-Renderer limitation.
- Add regression coverage for template path policy, variable edge cases, Templater-syntax rejection, Dataview REST error mapping, health status, and schema discoverability.

## [v0.6.6] - 2026-05-14

### Features
- Add append-only JSON-lines audit logging for vault mutations via `VAULT_AUDIT_LOG_PATH`.
- Audit records include UTC timestamp, token hash, client id/family, operation, target path, before/after size and checksum, request id, and `operation_status`.

### Reliability / Operator UX
- Audit logging covers MCP write/mutation tools plus signed direct uploads through `POST /upload/{id}`.
- Failed tool-level mutations emit `operation_status="error"` without rolling back the original tool result or turning audit failures into client-facing errors.

## [v0.6.5] - 2026-05-14

### Features
- Add Daily Note tools: `vault_daily_note_path`, `vault_daily_note_read`, and `vault_daily_note_append`.
- Add `VAULT_DAILY_NOTES_FOLDER`, `VAULT_DAILY_NOTES_FORMAT`, and `VAULT_DAILY_NOTES_TEMPLATE` so operators can align paths with their Obsidian Daily Notes setup.

### Reliability / Operator UX
- `vault_daily_note_append` creates missing daily notes through the existing verified `vault_append` write path, including read-back verification.
- Missing daily-note reads return `error_code="daily_note_not_found"` with `status_code=404` in the tool payload instead of silently creating a note.

## [v0.6.4] - 2026-05-12

### Features
- Add `vault_request_upload_url` plus signed `POST /upload/{upload_id}` direct uploads for agent-local binary files, avoiding MCP argument-size limits for PDFs and other attachments.

### Reliability / Operator UX
- Log direct upload completions and rejections, and steer tool descriptions away from legacy chunked upload flows for practical agent file transfer.
- Clean up binary-ingestion tool guidance so agents prefer `vault_request_upload_url` for real file uploads while keeping legacy `vault_upload_*` tools available until observed usage supports removal.
- Refresh the frontmatter index synchronously after `vault_move`, `vault_delete`, and `vault_delete_directory` so moved or deleted Markdown files do not remain as ghost paths in `vault_search_frontmatter`.
- Teach the frontmatter filesystem watcher to process move/rename events by removing the old path and indexing the new path.
- Disable HTTP access logs so short-lived signed upload URLs are not written to the service journal.

### Docs / Tests
- Document direct upload configuration (`VAULT_UPLOAD_URL_SECRET`, TTL limits) and add regression tests for signed upload success and bad-signature rejection.
- Add regression coverage for direct uploads, moved/deleted frontmatter paths, watchdog move events, and Linux-compatible hook tests.

## [v0.6.3] - 2026-05-07

### Features
- Extend `vault_search_frontmatter` with comparison operators (`lt`, `lte`, `gt`, `gte`), scalar membership (`in`), list membership (`list_contains`, `list_any`, `list_all`), and optional multi-filter AND queries for task-oriented frontmatter workflows.
- Make `vault_upload_init` return a tool-call-friendly default `part_size` plus `total_parts`, while still allowing callers to request an explicit chunk size.
- Add an optional OCR fallback for image-only PDFs in `vault_read` via `VAULT_PDF_OCR_ENABLED` and `VAULT_PDF_OCR_CMD`, keeping the default deployment lightweight unless an operator explicitly wires in an external OCR command.

### Reliability / Operator UX
- Verify text writes by reading files back after atomic write operations so `vault_write`, `vault_patch`, `vault_append`, replace flows, and frontmatter batch updates fail loudly instead of silently succeeding on truncated output.
- Surface `size_before` and `size_delta` on `vault_patch` results so unexpected shrinkage is easier to spot during targeted edits.
- Count non-Markdown vault files as valid wikilink targets in analytics so links such as `[[exports/report.pdf]]` no longer inflate broken-link findings.

### Docs / Tests
- Expand regression coverage for frontmatter search operators, multi-filter task queries, text-write verification failures, chunked-upload init sizing, non-Markdown wikilink targets, and OCR fallback behavior.
- Document the optional external OCR fallback and its configuration in the README.

## [v0.6.2] - 2026-05-04

This release smooths out practical binary-ingestion workflows, hardens the public health surface, and adds the first useful operator visibility into which MCP tools clients actually use.

### Features
- Add `vault_import_file` so mounted or local files can be copied into the vault without base64-wrapping them into the tool call first.
- Allow operators to extend the binary media-type allowlist via `VAULT_EXTRA_BINARY_MEDIA_TYPES_JSON` instead of forcing every practical file type into the default set.
- Add `vault-observe tool-usage` for a compact journal-based summary of MCP tool usage by client family and user agent.

### Reliability / Operator UX
- Cross-reference `vault_write_binary` and `vault_upload_*` in the tool descriptions so LLM clients discover the single-call vs. resumable path more reliably.
- Restrict detailed `/health` output to direct local callers by default, with `VAULT_HEALTH_ALLOW_REMOTE_DETAILS=true` as an explicit opt-in for remote detail.
- Carry best-effort request metadata (`client_family`, `client_ip`, `user_agent`, `mcp_protocol_version`) into tool-start logs so real Claude/ChatGPT usage patterns can be observed more clearly.
- Improve the observability CLI so it can reconstruct and parse the wrapped Rich/journalctl tool-start log format seen in production.

### Docs / Tests
- Document additive binary media-type config and local file imports in the README.
- Document the new observability CLI in the operations runbook.
- Add regression coverage for extra binary media types, allowlisted local file imports, health-detail gating, request-metadata binding, and wrapped-log observability parsing.

## [v0.6.1] - 2026-04-26

This release hardens the fork for more realistic live operation: safer large-file ingestion, direct URL-based imports, and a real subtree-boundary model so operators can expose only the parts of a vault they actually want MCP clients to see.

### Features
- Add a resumable binary upload flow with `vault_upload_init`, `vault_upload_part`, `vault_upload_status`, `vault_upload_commit`, and `vault_upload_abort` so larger LLM-generated files can recover from missing or retried chunks.
- Add `vault_import_url` so the server can import allowed binary files directly from HTTP(S) URLs instead of forcing every byte through a tool-call argument.
- Add `VAULT_INCLUDED_ROOTS` and `VAULT_EXCLUDED_PATH_PREFIXES` so operators can expose only selected vault subtrees and carve out scratch/machinery paths underneath them.

### Reliability / Operator UX
- Block `vault_reindex(full=false)` through the live MCP tool by default, not just full rebuilds, because incremental MCP-triggered refreshes still fan out into long-running vector-index rebuilds in practice.
- Add `VAULT_SEMANTIC_ALLOW_MCP_REINDEX` as the explicit opt-in switch for any MCP-triggered semantic reindexing, while keeping full rebuilds behind the existing `VAULT_SEMANTIC_ALLOW_MCP_FULL_REINDEX` gate.
- Update the README and operations runbook so live operators are pointed to `vault-semantic reindex --mode incremental/full` and the nightly job instead of the MCP reindex tool.
- Protect URL imports against private/local address SSRF by default, with `VAULT_IMPORT_URL_ALLOW_PRIVATE=true` as an explicit trusted-deployment opt-in.
- Enforce vault subtree policy consistently across path resolution, listing, search, analytics, frontmatter indexing, and semantic indexing so allowlists act as a real no-leak boundary.

### Docs / Tests
- Document subtree allowlisting and excluded prefixes in the README with operator examples.
- Add focused regression coverage for allowlisted-root and excluded-prefix behavior.
## [v0.6.0] - 2026-04-19

### Features
- Add `vault_batch_replace` for exact-string replacements across multiple files in one request.
- Add `vault_patch` and `vault_append` for lighter-weight targeted editing without requiring a full file rewrite.
- Add an optional post-write hook via `VAULT_MCP_POST_WRITE_CMD` for local follow-up automation after vault mutations.

### Reliability / Operator UX
- Preserve YAML frontmatter formatting more faithfully during `vault_write(merge_frontmatter=true)` and `vault_batch_frontmatter_update` by round-tripping through `ruamel.yaml`.
- Expand broken-link analytics with explicit ambiguous classifications and line/column metadata for findings.
- Surface post-write-hook enablement in `/health`.
- Preserve the OAuth `resource` parameter across login and approval redirects so stricter MCP clients keep their resource indicator intact during interactive authorize flows.
- Improve ChatGPT connector refresh compatibility by returning explicit root-probe content types, allowing `POST /` to reach the MCP transport, and normalizing wildcard or missing `Accept` headers on refresh-style MCP POSTs.
- Expand operational guidance for distinguishing root-probe/refresh failures from real `/mcp` transport failures during connector troubleshooting.

### Docs / Tests
- Document the post-write hook, format-stable frontmatter updates, and the new editing tools in the README and operations runbook.
- Add regression coverage for YAML formatting preservation, batch replace, patch/append, ambiguous wikilinks, and the hook execution model.
- Clarify in the README that the post-write hook is a trusted-operator feature for single-user or otherwise tightly controlled deployments.
- Document ChatGPT-specific refresh quirks and troubleshooting patterns in the README and operations runbook.

### Implementation Notes
- The format-stable frontmatter round-trip and lighter-weight edit primitives continue in the same direction as work consolidated by `jjsmackay`.
- The optional post-write hook was informed by `cruciblemining`, with this fork keeping the execution model intentionally stricter by avoiding shell invocation.

## [v0.5.2] - 2026-04-17

### Features
- Add direct PDF text extraction to `vault_read` and `vault_batch_read` via `pypdf`, including basic PDF metadata in the response.

### Reliability / Operator UX
- Keep other known binary formats on the clear rejection path so binary-read failures are differentiated from PDF support.
- Surface restart-relevant OAuth state more clearly through the health payload and startup logging so reconnect problems after service restarts are easier to diagnose.
- Document PDF-read behavior in the README and operations runbook.

## [v0.5.1] - 2026-04-17

Small follow-up release focused on making analytics output more actionable and string replacement more useful for real vault-normalization work.

### Features
- Extend `vault_str_replace` with optional `replace_all=true` so file-local normalization passes no longer require repeated single-hit calls.

### Analytics
- Fix wikilink analysis so source-relative links like `[[../target-note]]` are resolved against the note's own folder instead of always against the vault root.
- Classify broken wikilink findings into more useful buckets, including `repairable_path_mismatch` and `missing_target`.
- Expand `vault_analytics_summary` with a broken-link breakdown (`broken_wikilinks_repairable`, `broken_wikilinks_missing_target`) while keeping the overall count.

### Tests / Documentation
- Add regression coverage for `replace_all`, source-relative wikilinks, and repairable-vs-missing broken-link classification.
- Refresh the README release reference and tool descriptions for the new replace and analytics behavior.

## [v0.5.0] - 2026-04-16

This release turns the current fork backlog into a practical operator-focused package: better write primitives, better health visibility, better vault hygiene workflows, and a first read-only analytics layer.

### Features
- Add `vault_write_binary` for writing allowed binary files such as PNG, JPEG, WebP, GIF, SVG, and PDF from base64 input with overwrite protection and size limits.
- Add `vault_str_replace` for exact unique-string replacement without requiring a full file rewrite in the request.
- Add `vault_analytics_summary` for compact read-only vault hygiene summaries.
- Add `vault_analytics_findings` for detailed findings by category, including broken wikilinks, missing frontmatter, suspicious tag variants, and encoding issues.

### Operations
- Add a real `/health` endpoint that reports vault reachability, frontmatter-index state, semantic-engine status, heartbeat state, and uptime.
- Add optional push-style heartbeats via `VAULT_MCP_HEARTBEAT_URL` and `VAULT_MCP_HEARTBEAT_INTERVAL`.
- Expand `vault-semantic doctor` with JSON report writing and explicit UTF-8 repair flows (`--repair-utf8`, `--repair-encoding`, `--dry-run`).
- Add a dedicated operations runbook covering health/heartbeat, UTF-8 repair flow, reindex discipline, and analytics usage.

### Reliability and Safety
- Add atomic binary writes via a dedicated byte-write path instead of routing binary content through text-only writes.
- Keep binary writes on an allowlist of supported media types and extensions, guarded by a configurable decoded size limit.
- Make string replacement intentionally strict: replacement only succeeds when the target text occurs exactly once.
- Add tests for binary writes, exact string replacement, analytics summaries/findings, heartbeat-aware health payloads, and UTF-8 repair behavior.

### Documentation
- Refresh README for the new release, tool list, heartbeat configuration, analytics capabilities, and UTF-8 operator workflow.

## [v0.4.1] - 2026-04-15

Small maintenance and security release focused on safer OAuth persistence, better vault hygiene diagnostics, and one practical filesystem tool.

### Security
- Stop persisting dynamic OAuth client secrets in clear text on disk; store hashes instead.
- Keep backward-compatible loading so existing persisted client registrations continue to work and are migrated on read.

### Maintenance
- Add `vault_delete_directory` for empty-directory cleanup via `.trash/`, guarded by `confirm=true`.
- Add `vault-semantic doctor --scan-utf8` to report markdown files that are not valid UTF-8 and can break semantic indexing.
- Make UTF-8 doctor reporting resilient even when semantic search itself is disabled or not initialized.

### Documentation
- Update README and Linux deployment docs for the new directory-delete tool, UTF-8 scan workflow, and hashed-at-rest OAuth registration storage.
- Refresh the README tool count and current release reference.

## [v0.4.0] - 2026-04-12

This release turns the semantic-search work from an internal feature set into something that is easier to operate, observe, and keep healthy over time.

### Semantic Search
- Make semantic retrieval explicitly selectable via `vault_semantic_search(search_mode=hybrid|semantic|keyword)`.
- Keep `hybrid` as the default, while allowing direct comparison against pure semantic or pure keyword ranking.
- Add `vault-semantic-benchmark` for timing and result comparisons across query modes.

### Operations
- Add `vault-semantic` for direct operator workflows: `status`, `search`, `doctor`, and manual `reindex`.
- Add clearer progress logging for semantic cache load, full rebuilds, incremental rebuilds, and embedding batches.
- Add optional systemd templates for a nightly semantic full rebuild as a maintenance safety net.
- Deploy and verify the nightly timer in the Linux production setup.

### Documentation
- Update README and Linux deployment docs to document semantic operator tooling, explicit search modes, timer setup, and live monitoring commands.
- Clarify README client-connection guidance by separating client setup from deployment and adding practical ChatGPT connector notes.
- Record the active production timer setup and operational commands in the local deployment notes.

## [v0.3.0] - 2026-04-12

### Features
- Add optional semantic search with a persistent FAISS index and hybrid semantic+keyword scoring.
- Add `vault_tree` for compact nested vault structure discovery.
- Add semantic reindex tooling with full and incremental modes.
- Add configurable embedding backend selection via `VAULT_SEMANTIC_EMBED_BACKEND` (`auto`, `sentence`, `fastembed`).

### Security
- Require explicit consent after login in OAuth authorize flow before issuing auth codes.
- Tighten OAuth session cookie policy with `SameSite=Strict`.
- Restrict trusted forwarded headers via `VAULT_TRUSTED_PROXY_IPS` instead of trusting all proxies.
- Ignore symlinked files/directories in list/search/index paths to reduce indirect traversal risk.

### Reliability
- Add debounced frontmatter-change hooks to trigger incremental semantic index updates.
- Persist semantic manifest/path metadata and improve incremental update detection.

### Docs / Tests
- Update README for semantic backend options, security model, and proxy trust configuration.
- Expand tests for semantic tooling, OAuth consent flow, config validation, and symlink handling.

## [v0.2.0] - 2026-04-12

### Security
- Harden OAuth: validate `client_id` and `redirect_uri` on `/oauth/authorize`, and verify `client_id`/`client_secret` during code exchange.
- Stop leaking the shared OAuth client secret from `/oauth/register` (per-client secret is issued instead).
- Use constant-time bearer token comparison to mitigate timing attacks.

### Reliability
- Prevent frontmatter index leaks in `stateless_http` mode by making index startup idempotent and decoupling it from request lifecycle.

### Compatibility
- Fix YAML date/datetime serialization across read/search tools and harden Windows search behavior.
- Add an optional login gate for `/oauth/authorize` (auto-approve remains default for Claude/Cowork).

### Docs / CI
- Document the optional OAuth login gate and the in-memory OAuth state design.
- Add a pytest GitHub Actions workflow.
