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

The local source project was inspected read-only. Its actual implementation uses a private saved `xcom` account list for the daily fetch, plus the authenticated `TRACK_ACC` account as separate editorial context. A separate command syncs `xcom` from that account's current follows; daily collection does not refresh the follow list each run. Its retrieval uses SQLite/Ollama `bge-m3` with QMD fallback. This Skill now includes `x_fetch.py` to fetch explicitly configured handles through X's internal web GraphQL endpoints, using private `AUTH_TOKEN` session-cookie configuration; it is not the official X API. It does not update the follows list. The fetcher currently requests at most 40 timeline entries per configured handle and filters them to the selected time window. For a low-resource VPS, the portable Skill can send batched embeddings to an explicitly configured OpenAI-compatible HTTPS endpoint; it does not run BGE-M3 locally. No live X or embedding endpoint has been configured or tested.

The original README describes per-topic drafts as parallel, but the inspected implementation sets its worker count to one. The portable workflow supports concurrent independent drafts when the host agent can do so and serial execution otherwise.

## What is and is not included

Included: a provider-neutral post feed contract and offline preparation utility; an optional X web-session GraphQL fetcher for explicitly configured handles; an optional low-resource OpenAI-compatible embedding client; a single-SQLite post/vector index with top-k cosine retrieval and a 30-day default query window; explicitly opt-in expiry deletion/compaction; a callback-based Nanobot WeChat reply boundary; source-derived prompt templates; workflow guidance for the three editorial stages; explicit coverage reporting and no-news/failure distinction.

Not included: X developer API access, automatic following-list refresh, account lists or private configuration in the public repository, the user's `.env` token, LLM-generation integration, a daily scheduler, blog credentials, or a concrete Nanobot transport binding. The X fetcher uses the private web session and internal GraphQL, which may change or be rate-limited; live access has not been tested. The WeChat adapter needs the host's reply callback and has not been tested against a Nanobot installation. Audio/TTS is deliberately out of scope. It does not publish to X; any other external write still requires explicit user approval.
