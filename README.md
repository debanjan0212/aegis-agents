# aegis-agents

The Aegis agents, grouped into squads, each agent with one job.

> **Status: not started.** This repository holds the name for a planned piece of [Aegis](https://github.com/debanjan0212/aegis-war-room).
> Nothing runs from here yet. Today this code lives in `aegis/agents/` in aegis-war-room (all but the defender and Code Guard), and `runbooks/`.

Part of the Aegis family: [aegis-war-room](https://github.com/debanjan0212/aegis-war-room) (the orchestrator, and the family's front door) ·
[aegis-web](https://github.com/debanjan0212/aegis-web) (the sign-in console) · [aegis-infra](https://github.com/debanjan0212/aegis-infra) ·
[aegis-deploy](https://github.com/debanjan0212/aegis-deploy) · [aegis-pipelines](https://github.com/debanjan0212/aegis-pipelines). How they fit together:
[debanjan0212.github.io](https://debanjan0212.github.io/architecture/).

## When it starts

| | |
|---|---|
| **Phase** | 2 of the [roadmap](https://github.com/debanjan0212/aegis-war-room/blob/main/docs/ROADMAP.md) |
| **Added when** | A second person or team writes agents. |
| **Needs first** | aegis-contracts, aegis-guard and aegis-connectors published; an agent registry in the orchestrator; one agent proven callable over A2A. |
| **Publishes** | One image, run once per squad. |

A repository is added only when its trigger is met: each one costs something to run, to secure and to explain.

## What will live here

```text
aegis-agents/
├── aegis_agents/
│   ├── detect/           watch, triage
│   ├── investigate/      metrics, logs, traces, changes, topology, knowledge
│   ├── decide/           planner, challenger
│   ├── act/              executor, verifier
│   ├── communicate/      briefer, comms, scribe
│   ├── learn/            coach
│   └── serve.py          runs one squad as a service
├── cards/                one card per agent: its job, inputs, outputs, contract version, access
├── prompts/              prompts as files, reviewed like code
├── examples/runbooks/
├── tests/                per agent: its offline rules, and replays of recorded model answers
└── Dockerfile            one image; the squad is chosen by a setting
```

## Done when

Each squad runs as its own service with its own identity, a squad can be released without the others, and every agent meets the six conditions in the roadmap.

## Read more

- The design, step by step: [BLUEPRINT §2.8](https://github.com/debanjan0212/aegis-war-room/blob/main/docs/BLUEPRINT.md#28-aegis-agents-the-squads)
- Where it fits and when: [ROADMAP](https://github.com/debanjan0212/aegis-war-room/blob/main/docs/ROADMAP.md)
- The order the repositories are built in: [BLUEPRINT §3.1](https://github.com/debanjan0212/aegis-war-room/blob/main/docs/BLUEPRINT.md#31-the-order-to-build-in)

MIT licence.
