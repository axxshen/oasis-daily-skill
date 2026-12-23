# Oasis Daily Agent Skill

A portable Agent Skill and Python standard-library utilities for fetching authorized X posts through the signed-in web session's GraphQL endpoints, preparing the feed, and building a small SQLite semantic index with API embeddings. X fetching reads `AUTH_TOKEN` from the process environment; credentials are not bundled. The normal Skill output is its Markdown final answer; in a Nanobot weixin session, the host routes that answer to the current conversation, and host-managed cron is responsible for scheduling. The optional callback shim is not bound to a Nanobot instance and its real delivery has not been verified. This Skill never publishes to X.

Install or provide the complete `skills/oasis-daily` directory to a compatible agent. Python 3.9 or later is required. The feed-preparation, tone-check, SQLite index, and callback adapter use only the standard library. Embedding requires an explicitly configured OpenAI-compatible endpoint; no provider or model is assumed.

## Quickstart

```sh
python3 skills/oasis-daily/scripts/prepare_feed.py --now 2026-01-02T00:00:00Z < examples/feed.json
python3 skills/oasis-daily/scripts/prepare_feed.py --help
python3 -m unittest discover -s tests -v
```

Omit `--now` to use the current UTC time; use `--hours 48` to change the default 24-hour window. Input is read from standard input and normalized JSON is written to standard output; errors go to standard error with a nonzero exit status.

See the [feed contract](skills/oasis-daily/references/feed-contract.md), [architecture](docs/architecture.md), [security and privacy](docs/security-and-privacy.md), and [skill](skills/oasis-daily/SKILL.md). The example is entirely synthetic. MIT licensed.

## X session feed fetching

The included `scripts/x_fetch.py` fetches recent posts for explicitly configured handles through X's current web GraphQL endpoints. It is not the official X API: it uses the signed-in web session cookie `auth_token` (read from `AUTH_TOKEN`) and obtains the `ct0` CSRF cookie from X. Keep `AUTH_TOKEN` in the VPS secret manager or restricted `.env` used to set process environment variables; never put the cookie in the example/private YAML template, command arguments, or repository. `feed.accounts` in the private YAML supplies handles; the host/agent passes those values to the script. `--hours` defaults to 24 and accepts 1–168. The fetcher caps the scope at 200 handles, at 40 recent timeline entries per handle, and at 1,024 total output posts. X's internal GraphQL operation IDs can change, and rate limits/access restrictions can stop a run; failures exit nonzero without emitting a partial JSON feed. Tests use synthetic GraphQL responses only; live X access has not been tested in this repository.

Example, with `AUTH_TOKEN` already supplied securely by the host environment:

```sh
python3 skills/oasis-daily/scripts/x_fetch.py --handles "handle1,handle2" --hours 24 |
  python3 skills/oasis-daily/scripts/prepare_feed.py --hours 24
```

The host should read only the user's explicitly configured handles from the private YAML. Do not refresh the account's follows unless the user specifically requests that separate scope change. Fetching sends authenticated requests to X and is an external read; no content is posted to X.

## Low-resource API embeddings

For hosts without room for a local embedding model, `skills/oasis-daily/scripts/embedding_api.py` batches text to a configured OpenAI-compatible embeddings endpoint. It does not install or run Ollama/BGE-M3. Set these environment variables outside the repository:

- `OASIS_EMBEDDINGS_URL`: full HTTPS `/v1/embeddings` endpoint
- `OASIS_EMBEDDINGS_API_KEY`: provider key, supplied through the VPS secret manager or a permission-restricted environment file
- `OASIS_EMBEDDINGS_MODEL`: provider's embedding model ID
- Optional: `OASIS_EMBEDDINGS_BATCH_SIZE` (default 32, maximum 32), `OASIS_EMBEDDINGS_TIMEOUT` (default 30 seconds), `OASIS_EMBEDDINGS_MAX_ATTEMPTS` (default 3), and `OASIS_EMBEDDINGS_CACHE` (default `~/.cache/oasis-daily/embeddings.sqlite3`). The standalone cache stores at most 12,000 entries and is hard-limited to 256 MiB.

Input is one JSON object on stdin, for example `{"texts":["text one","text two"]}`; run it with `python3 skills/oasis-daily/scripts/embedding_api.py < request.json`. Inputs are limited to 256 texts, 16,384 UTF-8 bytes per text; API batches are at most 32, vector dimensions at most 3,072, and each response at most 8 MiB. Output contains the model, vector dimension, and vectors. The standalone SQLite cache stores endpoint/model, a SHA-256 text hash, float32 vectors, and write timestamps; it does not store raw text or the API key. Its 30-day retention is a logical read window: expired rows are ignored but not deleted automatically. `--prune-cache` explicitly deletes expired rows; `--vacuum` is a separate explicit opt-in. The feed index disables this separate cache and stores post metadata plus float32 vectors in its own single SQLite file. Changing model or endpoint creates a distinct index namespace, so re-index the feed before searching it. Text sent to the embedding endpoint is disclosed to that provider; use only a user-authorized endpoint. Tests use synthetic responses only; no live provider has been tested.

## Lightweight SQLite retrieval and 30-day window

`skills/oasis-daily/scripts/feed_index.py` stores posts and float32 vectors in one SQLite database. Hard limits are 30,000 posts total, 16,384 UTF-8 bytes per post body, 4,096 metadata bytes per row, 3,072 vector dimensions, 8,192 query bytes, top-k 100, a 1,024-post input batch, and 32 posts per embedding request. JSON stdin is capped at 32 MiB. SQLite rows stream through the cosine scan; the heap retains at most 100 results (up to about 1.56 MiB of raw post text), with a 2 MiB SQLite page cache and mmap disabled. The database itself has a 1.25 GiB SQLite page limit. These are code-enforced bounds, not a measured whole-process RSS limit; Python object overhead, host page cache, and logs remain outside that guarantee.

Search uses a 30-day window by default, but this is not physical deletion. Old rows remain until explicit prune. The standalone embedding cache is not used by `feed_index`; on its own it is limited to 12,000 entries/256 MiB and has a 30-day logical read window, while expired rows stay on disk until `--prune-cache`. Index and cache cleanups never run automatically. For the index, use explicit `prune` or `index --cleanup`; either may invoke `VACUUM` only after a deletion.

```sh
# Requires the three OASIS_EMBEDDINGS_* settings above; this sends uncached post text to that API.
python3 skills/oasis-daily/scripts/prepare_feed.py --hours 24 < authorized-feed.json |
  python3 skills/oasis-daily/scripts/feed_index.py --db ~/.local/share/oasis-daily/feed.sqlite3 index

python3 skills/oasis-daily/scripts/feed_index.py --db ~/.local/share/oasis-daily/feed.sqlite3 search --query "topic" --top-k 10

# Explicit opt-in only: delete old index rows and compact (no embedding API call).
python3 skills/oasis-daily/scripts/feed_index.py --db ~/.local/share/oasis-daily/feed.sqlite3 prune --retention-days 30

# Explicitly remove expired standalone cache rows; VACUUM is separately opt-in.
python3 skills/oasis-daily/scripts/embedding_api.py --prune-cache --cache-path ~/.cache/oasis-daily/embeddings.sqlite3 --retention-days 30
python3 skills/oasis-daily/scripts/embedding_api.py --prune-cache --cache-path ~/.cache/oasis-daily/embeddings.sqlite3 --retention-days 30 --vacuum
```

Disk planning: the index cap is 1.25 GiB and the separate API cache cap is 256 MiB; the cache is disabled for index operations, though an older cache file can still occupy disk. Reserve at least 512 MiB for host logs, temporary files, and unrelated work, and before explicit index `VACUUM` require free space of at least the current database size plus that reserve. A worst-case 1.25 GiB index may need roughly another database-sized temporary copy during `VACUUM`; this is an estimate, not a guarantee. A nominal 2.7 GB free-space budget would leave roughly 0.76 GiB after a max-size temporary copy plus 512 MiB reserve, before unmodelled writes. This figure is arithmetic only; VPS free space and log rotation have not been checked. The scripts do not rotate logs.

`prepare_feed.py` also enforces a 32 MiB stdin byte cap, at most 1,024 input posts, and UTF-8 byte caps of 256 for `id`, 2,048 for `url`, 512 for `author`, 256 for `handle`, 16,384 for `text`, and 64 for `created_at`; combined metadata is capped at 4,096 bytes per row. Oversized or invalid input exits 2, writes an `error:` to stderr, and emits no JSON to stdout. Index input is also capped at 32 MiB, and programmatic iterable indexing consumes at most 1,025 posts to detect the 1,024 limit.

The index stores full post text and vectors; protect the database and parent directory. If page-size or disk limits stop an indexing transaction, the current chunk rolls back; earlier 32-post chunks may already be committed and the error indicates that a safe rerun can skip them. Cleanup commits deletion before `VACUUM`; a failed compaction does not restore deleted rows. Back up before real maintenance, and do not run it if the free-space check fails.

## Nanobot WeChat host routing

The normal Skill output is its final Markdown answer. In the current Nanobot setup, the host routes that answer to the active `weixin` conversation; the Skill does not call a WeChat API. Scheduling is owned by the host's cron, not a Skill-created schedule. `nanobot_delivery.py` is an optional callback shim with synthetic-only unit tests; no callback is bound to the current host and no actual delivery has been verified. If used in a future integration, the host must provide and authorize the callback; do not infer send success from a callback invocation.

## Tone preservation check

After the assistant-editor proposals and chief-editor synthesis, check the optional tone pass against the chief-editor draft:

```sh
python3 skills/oasis-daily/scripts/check_tone.py base.md candidate.md --show "绿洲日报" --deep-dive "深度"
```

Use the configured show name and deep-dive label. The checker compares YAML frontmatter and ordered `##` headings exactly between drafts, requires the configured closing and transition lines in the candidate, and checks retention of numeric tokens and Chinese parenthetical markers. It exits nonzero with a reason on failure and never rewrites either file. It does not verify facts or semantic equivalence; editorial review is still required. On failure, retain the base draft. Oasis Daily is text-only: no TTS.
