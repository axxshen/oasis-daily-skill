# Oasis Daily Agent Skill

An initial, public-safe specification for an Agent Skill that turns a user's authorized X-following feed into a daily digest. This is a project skeleton, **not a ported or runnable digest pipeline**.

The skill is in [`skills/oasis-daily/SKILL.md`](skills/oasis-daily/SKILL.md), using the open Agent Skills directory convention. Give that directory to a compatible agent according to its installation instructions. The user must provide or connect authorized X data acquisition and any model or publication tools; this repository supplies none of these integrations or credentials.

Authoring guidance: [OpenAI — Build skills](https://developers.openai.com/plugins/build/skills) and [OpenAI API — Skills](https://developers.openai.com/api/docs/guides/tools-skills).

The default deliverable is a text digest. Audio and publication are optional and require suitable user-provided tools. External writes, including publication, require explicit user approval.

See [architecture](docs/architecture.md) and [security and privacy](docs/security-and-privacy.md) for scope and open questions. Run the offline checks with:

```sh
python3 -m unittest discover -s tests -v
```

Licensing is undecided and requires the owner's decision. No license is included.
