---
name: oasis-daily
description: Create a sourced daily text digest from a user's authorized X-following feed; use when the user requests an Oasis Daily digest or a summary of recent posts from their followed accounts.
---

# Oasis Daily

Turn an authorized feed into a concise, sourced digest. The bundled utility prepares feed JSON locally; it does not provide X access.

## Inputs

- User-provided feed data or a user-connected, authorized X acquisition tool, plus the account/feed scope.
- Digest date, time zone, and time window. The source project's README claims collection from configured accounts over the preceding 24 hours; use that window only when appropriate and clarify an ambiguous boundary.
- User-provided or connected model tools if needed, and optional audio or publication tools. No credentials or integrations are bundled.
- Language, audience, and desired length if specified; otherwise use reasonable defaults and state material assumptions.

## Workflow

1. Confirm the available authorized source, scope, and time window. Fetch only through the user's authorized means or use supplied data. Do not invent access or results.
2. Map the authorized data to the feed contract and run `python3 <skill-directory>/scripts/prepare_feed.py --hours 24 < feed.json`; set the agreed window and optionally `--now` as needed. See [the feed contract](references/feed-contract.md) for field and boundary details. Retain attribution and identify missing coverage or inaccessible content.
3. Group relevant items by topic and draft a concise digest. Distinguish source claims from verified facts, preserve uncertainty, and avoid unsupported additions. Use available model or retrieval tools only if appropriate and authorized.
4. Review the draft for accuracy against the available source material, attribution, duplication, and coverage. Present the text to the user with the window and limitations.
5. If requested and tools are available, prepare audio or a publication draft. Before publishing or performing any other external write, obtain explicit user approval for the specific action and destination. Only then perform that action.

## Output

Provide a text digest with a title, date and time zone, covered window, topic sections, concise summaries, and source links or identifiers. Include relevant coverage gaps and assumptions. Audio and publication are optional and never prerequisites for text output.

## Stop conditions

Stop and ask for the missing input if there is no authorized source or the requested scope cannot be determined. Report unavailable tools, insufficient source material, or failed acquisition rather than fabricating a digest. Stop before any external write until the user explicitly approves it; do not treat a request for a digest as publication approval.
