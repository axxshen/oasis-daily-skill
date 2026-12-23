---
name: oasis-daily
description: Create a sourced daily text digest from a user's authorized X-following feed; use when the user requests an Oasis Daily digest or a summary of recent posts from their followed accounts.
---

# Oasis Daily

Preserve the Oasis Daily editorial sequence: a 24-hour feed from the configured X follow snapshot, per-topic assistant-editor proposals, one chief-editor synthesis, then a lossless tone pass. Deliver a text-only Markdown daily report. The bundled utility prepares feed JSON locally; it does not provide X access. See [the verified original workflow](references/original-workflow.md) and [the prompt templates](references/prompts/editor.md).

## Inputs

- User-provided or connected authorized X data acquisition, with a saved list of accounts to fetch. The original implementation uses its saved `xcom` account list for the daily 24-hour fetch; refreshing that list from the authenticated account's live follows is a separate operation. Never copy account lists or credentials into the public skill.
- User-provided or connected model/retrieval tools. No credentials or integrations are bundled; do not invent access. On a low-resource host, the optional `scripts/embedding_api.py` client can request embeddings from a user-authorized OpenAI-compatible endpoint; it does not run a local embedding model.
- Private user configuration for topic list, brand/show/host/section labels, and optional editorial context. Keep it outside this public repository.
- Digest date, timezone, and time window. The original source's default fetch window is the trailing 24 hours; define the exact endpoint/clock when it matters.

## Workflow

1. Confirm the user's authorized data source, the saved account-scope snapshot, and the 24-hour window. Do not silently refresh follows; that is a distinct operation. Report which accounts/scope were actually covered without exposing credentials.
2. Fetch posts and prepare them with `python3 <skill-directory>/scripts/prepare_feed.py --hours 24 < feed.json`. Retain source full name, handle, timestamp, URL, text, and repost attribution where available. State gaps and incomplete coverage.
3. For each configured topic, retrieve relevant posts and create a separate assistant-editor proposal using [topic-draft.md](references/prompts/topic-draft.md). Preserve all useful signals and source attribution. Run independent proposals concurrently if the agent supports it; otherwise run them sequentially. For a low-resource VPS, `scripts/feed_index.py` stores prepared post text and float32 API vectors in one SQLite file and returns top-k cosine matches; the default query window is 30 days. The indexer uses the explicitly configured API endpoint/model and does not run a local model. Do not send post text to a provider without user authorization. Cleanup is off by default; run `prune --retention-days 30` or add `index --cleanup --retention-days 30` only when the operator explicitly chooses deletion and compaction. Treat tool/model errors as failures, not as “no news.”
4. Give every topic proposal to one chief editor using [editor.md](references/prompts/editor.md), plus private branding and recent deep-dive context if available. Merge duplicate events, cover each topic, and create a deep dive only when supported by the day's evidence. Do not invent missing facts.
5. Apply the default [tone-pass prompt](references/prompts/tone-pass.md) using the [tone profile](references/prompts/tone-profile.md) as a conservative post-edit only. Follow its restrictions; preserve facts, dates, source attribution, uncertainty, numbers, frontmatter, and headings. Run `python3 <skill-directory>/scripts/check_tone.py base.md candidate.md --show "SHOW" --deep-dive "DEEP_DIVE"`; on failure keep the base chief-editor draft and report the failure. The checker mirrors the original structural/token checks. It does not verify facts or semantic equivalence; review those separately. It never rewrites the input files.
6. Deliver the final Markdown daily report as the user-facing reply. If the Nanobot host supplies a bound `send_reply(text, recipient)` callback, use `scripts/nanobot_delivery.py` to pass the report to that existing WeChat route; `OASIS_WECHAT_RECIPIENT` is optional, and an unset recipient should use the active conversation. If the host callback is unavailable, return the Markdown as ordinary Skill output and do not claim that a message was sent or invent a transport/API. This Skill never publishes to X.


## Output

Provide the final Oasis Daily Markdown report, with YAML frontmatter, opening, topic sections, an evidence-backed deep dive only when warranted, and a closing. Include its date, timezone/window, source links or IDs, scope and material coverage gaps. Text is the only required product; do not generate audio or request TTS.

## Stop conditions

Stop and ask for the missing input if there is no authorized source or the requested scope cannot be determined. Report unavailable tools, insufficient source material, or failed acquisition rather than fabricating a digest. Stop before any external write; explicit user approval is required for the specific destination and content. Do not treat a request for a digest as publication approval.
