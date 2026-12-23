# Oasis Daily Agent Skill

A portable Agent Skill and Python standard-library utility for preparing an authorized feed for a sourced daily digest. It does not acquire X access, generate a digest, or publish one. An agent must supply the feed through user-authorized means, draft and review the digest, and obtain explicit user approval for each external write and destination.

Install or provide the complete `skills/oasis-daily` directory to a compatible agent. Python 3.9 or later is required for the utility. No packages or provider integrations are required.

## Quickstart

```sh
python3 skills/oasis-daily/scripts/prepare_feed.py --now 2026-01-02T00:00:00Z < examples/feed.json
python3 skills/oasis-daily/scripts/prepare_feed.py --help
python3 -m unittest discover -s tests -v
```

Omit `--now` to use the current UTC time; use `--hours 48` to change the default 24-hour window. Input is read from standard input and normalized JSON is written to standard output; errors go to standard error with a nonzero exit status.

See the [feed contract](skills/oasis-daily/references/feed-contract.md), [architecture](docs/architecture.md), [security and privacy](docs/security-and-privacy.md), and [skill](skills/oasis-daily/SKILL.md). The example is entirely synthetic. MIT licensed.

## Tone preservation check

After the assistant-editor proposals and chief-editor synthesis, check the optional tone pass against the chief-editor draft:

```sh
python3 skills/oasis-daily/scripts/check_tone.py base.md candidate.md --show "绿洲日报" --deep-dive "深度"
```

Use the configured show name and deep-dive label. The checker compares YAML frontmatter and ordered `##` headings exactly between drafts, requires the configured closing and transition lines in the candidate, and checks retention of numeric tokens and Chinese parenthetical markers. It exits nonzero with a reason on failure and never rewrites either file. It does not verify facts or semantic equivalence; editorial review is still required. On failure, retain the base draft. Oasis Daily is text-only: no TTS.
