# Security

This service puts a model between a person's question and tools that touch a cluster. Assume the model can be fooled
by anything it reads. What it can cause must be limited by code, not by the prompt.

## What it defends, and how it is tested

| Threat | The rule | Tested with |
|---|---|---|
| The model asks for a tool it should not have | The guard's verdict comes before any tool request. A refused call is never sent | a made-up tool, a namespace off the list, a change aimed at a protected name |
| The model is talked into a change | A change stops the run until an admin decides. Nothing is sent while it waits | the tool stand-in sees no request before the go |
| A forged or borrowed go | The decision must come from an admin of the run's own tenant, for the exact fingerprint that is waiting | a reader, the service itself, another tenant's admin, a different fingerprint, a second decision |
| The approved call being swapped | The go becomes a token for one fingerprint. The tool checks it with the public key | the tool stand-in verifies every token with the real aegis-guard code |
| A planted instruction in a log | Lines the tools set aside are recorded for people and never added to the model's messages | the next request to the model is searched for the planted line |
| A person's token leaking onward | The service signs in as itself with client credentials. A person's token stays here | every request to every stand-in is checked for whose token it carries |
| Things happening off the record | Each step is recorded before the next. If recording fails, the run stops and nothing more is sent | the recorder switched off |
| The model plays down a change to get it approved | The risk shown to the approver is worked out from facts the service looks up: copies from the read tool, failures from the recorder. A name that is not a Kubernetes name is shown as the highest risk | numbers and text planted in the arguments |
| A model that never stops | Eight model steps, five tool calls per step, a time limit on waiting | a model that asks for tools twenty times |
| Too many runs at once | A fixed number of runs in progress. More are refused with 429 | a second ask while the first is stuck |
| A waiting run surviving shutdown | Stopping the service releases waiting runs at once, with nothing changed | the service stopped while a run waits |
| A client secret over plain HTTP | The token address must be `https`, or this machine | uses the same rule as the sign-in check |

The prompt also tells the model not to follow instructions in tool output and not to retry refused calls. That is the
weakest layer and nothing above depends on it.

## What it does not cover

- **A wrong answer.** The model can misread what the tools returned. The record shows what it actually saw.
- **What a cloud model does with the question and the tool output.** Both are sent to whichever model iris routes to.
  Tool output is already cleaned of secrets by aegis-connectors. Use the local model for anything that must not leave.
- **An admin approving their own request.** Not prevented yet.
- **Runs across a restart.** They are lost. See the README.

## Dependencies

`fastapi`, `uvicorn`, `httpx2`, `pydantic`, `PyYAML`, `PyJWT` with `cryptography`, and aegis-contracts and aegis-guard at
pinned commits. No agent framework: the loop is about a hundred lines and every line of it is a guard rail you can read.
Versions and checksums are in `requirements.lock`. The weekly security run audits them.

## Reporting a problem

Open a private report under the repository's **Security** tab, "Report a vulnerability". Do not open a public issue.
