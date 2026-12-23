# Original workflow and portability contract

This skill is based on the user's existing Oasis Daily project. It preserves the editorial sequence while separating it from private account data, local infrastructure, and a particular agent/model CLI.

## Source-project behavior verified locally

1. `xcom/daily_fetch.py` fetches the preceding 24 hours for handles listed under the private `xcom` configuration. It also fetches the `TRACK_ACC` account separately for editor context. It writes source Markdown and stores fetched posts in the local tweet database.
2. `xcom/fetch_following.py` is a separate operation that can synchronize the configured `xcom` list from the authenticated `TRACK_ACC` account's live following list. The daily fetch does not itself refresh the follow list each morning; it uses the saved configuration. Therefore, a daily run covers the configured snapshot, which may be narrower or older than the current live follow list.
3. Retrieval is organized by configured `qmd_topics`. The project README describes SQLite + Ollama `bge-m3` retrieval as the main path and QMD as fallback.
4. **Assistant-editor stage:** one short proposal per topic, using `prompts/topic_draft.md`; each proposal should retain every useful signal and source attribution. The original implementation gathers topic drafts in a worker pool, but the currently inspected source sets `max_workers` to 1, so that checkout executes the calls serially despite the parallel-stage description. A portable agent may run them concurrently when supported, or sequentially without changing their independent per-topic semantics.
5. **Chief-editor stage:** combine all topic proposals using `prompts/editor.md`. Merge duplicated events, cover each topic, and choose a deep dive only when the evidence supports one. The prompt includes configurable show/host/section values and recent deep-dive context to reduce repetition.
6. **Tone pass:** apply the default `morning-explainer-pilot-v1` tone profile to the complete factual draft, using the original tone-pass constraints. The tone pass only rewrites expression. The original implementation can explicitly disable the profile; otherwise it runs by default. Its `tone_pipeline.py` checks frontmatter, headings, fixed lines, numbers, and parenthetical markers; it does not prove every factual claim true. A failed validation must preserve the base draft and report the failure, never silently publish a changed version.
7. Deliver the final Markdown daily-report artifact. Text is the product. Audio/TTS is deliberately excluded from this skill.

## Portable boundary

The skill accepts feed records produced by any authorized connector and uses `scripts/prepare_feed.py` for window filtering, deduplication, and normalization. It does not bundle X authentication, private account lists, the original private configuration, Ollama/QMD services, a particular model CLI, scheduler, or blog credentials. An agent should use its available authorized connectors and model tools, and report incomplete coverage.

The local source checkout was inspected read-only. Its private `.env`, authentication token, and configured account handles are not copied into this repository. For live validation, run only after the user understands that the existing X fetcher uses session authentication and unofficial X web GraphQL endpoints, which may be rate-limited or carry account-restriction risk. Prefer an isolated output directory and the smallest useful read-only probe; do not write fetched data to this public repository.