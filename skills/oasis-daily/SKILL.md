---
name: oasis-daily
description: Create a sourced daily text digest from a user's authorized X-following feed; use when the user requests an Oasis Daily digest or a summary of recent posts from their followed accounts.
---

# Oasis Daily

Preserve the Oasis Daily editorial sequence: a 24-hour feed from the configured X follow snapshot, per-topic assistant-editor proposals, one chief-editor synthesis, then a lossless tone pass. Deliver a text-only Markdown daily report. The bundled utility prepares feed JSON locally; it does not provide X access. See [the verified original workflow](references/original-workflow.md) and [the prompt templates](references/prompts/editor.md).

## Inputs

- Authorized X data acquisition. This Skill includes `scripts/x_fetch.py`, which can fetch explicitly configured handles through X's internal web GraphQL endpoints using the `AUTH_TOKEN` environment variable; it is not the official X API. If the host cannot safely provide that environment variable, require a user-provided feed instead. Never copy the auth cookie into YAML, command arguments, output, or repository.
- User-provided or connected model/retrieval tools. No credentials or integrations are bundled; do not invent access. On a low-resource host, the optional `scripts/embedding_api.py` client can request embeddings from a user-authorized OpenAI-compatible endpoint; it does not run a local embedding model.
- Private user configuration for topic list, report labels, explicitly selected handles and time window. Keep this configuration outside the public repository. Do not refresh follows unless separately requested.

## Workflow

1. Confirm the user's explicit account scope, X session availability, and time window. `x_fetch.py` reads only the configured handles; it never refreshes follows. Fetching uses X's private web GraphQL endpoints, requires `AUTH_TOKEN` through the host environment, and may be blocked by X changes, session expiry, or rate limits. If fetch fails, report that it failed and emit no digest based on incomplete input.
2. Fetch and prepare posts: `AUTH_TOKEN` must be supplied privately in the process environment; pass configured handles using `python3 <skill-directory>/scripts/x_fetch.py --handles "handle1,handle2" --hours 24 | python3 <skill-directory>/scripts/prepare_feed.py --hours 24`. The fetcher caps at 200 handles, 40 recent timeline entries per handle, and 1,024 total posts; it fails closed on larger results. Retain source handle, timestamp, URL, text, and repost attribution where available. Never expose the cookie or log it. State gaps and incomplete coverage.
3. For each configured topic, retrieve relevant posts and create a separate assistant-editor proposal using [topic-draft.md](references/prompts/topic-draft.md). Preserve all useful signals and source attribution. Run independent proposals concurrently if the agent supports it; otherwise run them sequentially. For a low-resource VPS, `scripts/feed_index.py` stores prepared post text and float32 API vectors in one SQLite file and returns top-k cosine matches; the default query window is 30 days. The indexer uses the explicitly configured API endpoint/model and does not run a local model. Do not send post text to a provider without user authorization. Cleanup is off by default; run `prune --retention-days 30` or add `index --cleanup --retention-days 30` only when the operator explicitly chooses deletion and compaction. Treat tool/model errors as failures, not as “no news.”
4. Give every topic proposal to one chief editor using [editor.md](references/prompts/editor.md), plus private branding and recent deep-dive context if available. Merge duplicate events, cover each topic, and create a deep dive only when supported by the day's evidence. Do not invent missing facts.
5. Apply the default [tone-pass prompt](references/prompts/tone-pass.md) using the [tone profile](references/prompts/tone-profile.md) as a conservative post-edit only. Follow its restrictions; preserve facts, dates, source attribution, uncertainty, numbers, frontmatter, and headings. Run `python3 <skill-directory>/scripts/check_tone.py base.md candidate.md --show "SHOW" --deep-dive "DEEP_DIVE"`; on failure keep the base chief-editor draft and report the failure. The checker mirrors the original structural/token checks. It does not verify facts or semantic equivalence; review those separately. It never rewrites the input files.
6. Deliver the final Markdown daily report as the user-facing reply. If the Nanobot host supplies a bound `send_reply(text, recipient)` callback, use `scripts/nanobot_delivery.py` to pass the report to that existing WeChat route; `OASIS_WECHAT_RECIPIENT` is optional, and an unset recipient should use the active conversation. If the host callback is unavailable, return the Markdown as ordinary Skill output and do not claim that a message was sent or invent a transport/API. This Skill never publishes to X.


## Output

Provide the final Oasis Daily Markdown report, with YAML frontmatter, opening, topic sections, an evidence-backed deep dive only when warranted, and a closing. Include its date, timezone/window, source links or IDs, scope and material coverage gaps. Text is the only required product; do not generate audio or request TTS.

## Stop conditions

Stop and ask for the missing input if there is no authorized source or the requested scope cannot be determined. Report unavailable tools, insufficient source material, or failed acquisition rather than fabricating a digest. Stop before any external write; explicit user approval is required for the specific destination and content. Do not treat a request for a digest as publication approval.
