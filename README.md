# Bug Hunter Agents

Agents hunt bugs: property-based fuzzing hunters with different
strategies (boundary, mutation, stateful) swarm seeded buggy modules,
findings are minimised automatically, and novel crashes earn bounties.

Work in progress — see `CONTRACT.md` for the build contract and
`SPEC.md` (landing with slice B) for the hunt protocol.

Honest limits up front: the bugs are seeded, the targets are toys, and
hunters only ever execute this repo's own target modules. This is a
research example of strategy diversity + minimisation + novelty
economics, not a production fuzzer.

MIT licensed. Part of the GeltraxGT crazy-concepts series.
