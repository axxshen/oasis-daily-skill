# Architecture

This skill now follows the user's original Oasis Daily editorial sequence while keeping the data-acquisition and model providers replaceable:

```text
configured X follow snapshot
  → trailing 24-hour post collection
  → JSON feed normalization/window/deduplication (prepare_feed.py)
  → per-topic retrieval and assistant-editor proposals
  → single chief-editor synthesis (daily Markdown with YAML frontmatter)
  → conservative tone rewrite + preservation checks
  → text-only report
```

The local source project was inspected read-only. Its actual implementation uses a private saved `xcom` account list for the daily fetch, plus the authenticated `TRACK_ACC` account as separate editorial context. A separate command syncs `xcom` from that account's current follows; daily collection does not refresh the follow list each run. Its retrieval uses SQLite/Ollama `bge-m3` with QMD fallback. Topic prompt, chief-editor prompt, and conservative tone profile are packaged in `skills/oasis-daily/references/prompts/`; private accounts and configuration are not.

The original README describes per-topic drafts as parallel, but the inspected implementation sets its worker count to one. The portable workflow supports concurrent independent drafts when the host agent can do so and serial execution otherwise.

## What is and is not included

Included: a provider-neutral post feed contract and offline preparation utility; source-derived prompt templates; workflow guidance for the three editorial stages; explicit coverage reporting and no-news/failure distinction.

Not included: X authentication or scraping, account lists, the user's `.env` token, the original private configuration, a retrieval/model runtime, a daily scheduler, or blog credentials. The Skill cannot create universal X access. Audio/TTS is deliberately out of scope. Publishing remains an external write and requires explicit user approval.
