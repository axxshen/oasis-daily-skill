# Architecture

An agent obtains data using a user-authorized source and maps it to the [feed contract](../skills/oasis-daily/references/feed-contract.md). The offline Python utility validates every row, filters the trailing window, sorts and deduplicates, and returns normalized JSON. It performs no network requests. The agent then selects material, drafts and reviews a sourced digest, reports coverage limitations, and presents it to the user. Optional audio and publication depend on separately provided tools; each external write requires explicit user approval for its action and destination.
