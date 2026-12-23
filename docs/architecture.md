# Architecture

This is an initial specification, not a fully ported runtime. No pipeline, integrations, prompts, or deployment behavior are implemented here.

## Verified source-project facts

The source project uses Python and a shell orchestrator, privately configured X account fetching, SQLite/Ollama/QMD retrieval, multi-stage Gemini editing, optional audio generation, and blog publication. Its README claims daily collection from configured accounts over the previous 24 hours. These facts describe the source project, not capabilities supplied by this repository.

## Proposed portable workflow

Authorized feed input → windowing and attribution → optional retrieval → digest drafting and review → text output. Optional audio and publication are separate stages and depend on user-provided tools. External writes require explicit user approval. Implementations may substitute tools as long as they preserve authorization, provenance, and review boundaries.

## Assumptions and open questions

- Assumption: supplied posts can contain enough timestamps and identifiers to apply the chosen window and cite sources; missing metadata must be reported.
- Open: supported acquisition interfaces, permissions, rate limits, and completeness guarantees.
- Open: retrieval interfaces, data retention, editorial prompts, quality criteria, and model choices for a future implementation.
- Open: timezone defaults, selection policy, audio formats, publication destinations, and deployment model.
- Open: licensing requires the owner's decision.
