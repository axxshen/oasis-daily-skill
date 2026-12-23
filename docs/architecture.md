# Architecture

This skill now follows the user's original Oasis Daily editorial sequence while keeping the data-acquisition and model providers replaceable:

```text
configured X follow snapshot
  → trailing 24-hour post collection
  → JSON feed normalization/window/deduplication (prepare_feed.py)
  → optional remote API embeddings + bounded single-SQLite retrieval/index (feed_index.py)
  → per-topic assistant-editor proposals
  → single chief-editor synthesis (daily Markdown with YAML frontmatter)
  → conservative tone rewrite + preservation checks
  → final Markdown answer returned to host (host routes normal weixin replies)
```

The local source project was inspected read-only. Its actual implementation uses a private saved `xcom` account list for the daily fetch, plus the authenticated `TRACK_ACC` account as separate editorial context. A separate command syncs `xcom` from that account's current follows; daily collection does not refresh the follow list each run. Its retrieval uses SQLite/Ollama `bge-m3` with QMD fallback. For a low-resource VPS, the portable Skill uses a standard-library client to send batched embeddings to an explicitly configured OpenAI-compatible HTTPS endpoint; it does not run BGE-M3 locally. `feed_index.py` stores prepared posts and float32 vectors together in one SQLite database. It enforces 30,000 total rows, 16,384 UTF-8 bytes per post, 4,096 metadata bytes per row, 3,072 vector dimensions, 8,192 query bytes, top-k 100, a 1,024-post input batch, 32-post embedding batches, and a 1.25 GiB SQLite page limit. Index stdin is capped at 32 MiB. Search defaults to a 30-day window and streams vector rows, retaining only top-k results. A separate API cache is disabled for index operations; if used standalone it is capped at 12,000 entries/256 MiB with a 30-day logical expiry. No live provider endpoint has been configured or tested. Topic prompt, chief-editor prompt, and conservative tone profile are packaged in `skills/oasis-daily/references/prompts/`; private accounts and configuration are not.

The original README describes per-topic drafts as parallel, but the inspected implementation sets its worker count to one. The portable workflow supports concurrent independent drafts when the host agent can do so and serial execution otherwise.

## What is and is not included

Included: a provider-neutral post feed contract and offline preparation utility; an optional low-resource OpenAI-compatible embedding client; a single-SQLite post/vector index with top-k cosine retrieval and a 30-day default query window; explicitly opt-in expiry deletion/compaction; a callback-based Nanobot WeChat reply boundary; source-derived prompt templates; workflow guidance for the three editorial stages; explicit coverage reporting and no-news/failure distinction.

Not included: X authentication or scraping, account lists, the user's `.env` token, the original private configuration, LLM-generation integration, a daily scheduler, blog credentials, or a concrete Nanobot transport binding. The WeChat adapter needs the host's reply callback and has not been tested against a Nanobot installation. The Skill cannot create universal X access. Audio/TTS is deliberately out of scope. It does not publish to X; any other external write still requires explicit user approval.
