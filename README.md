# aegis-agents

The agents. Today there is one, **Ask**: you ask a question about your systems in plain words, and it answers by
looking at the cluster, not by guessing. If a change would help, it stops and waits for an admin's go.

```text
you ask ──▶ Ask ──▶ model (through iris) ──▶ "I want to list the pods in shop"
                     │
                     ├─ guard: is that allowed?          allow / ask a person / refuse
                     ├─ tools (aegis-connectors)         run it, clean what comes back
                     └─ record (clio)                    every step, before the next one happens
```

Part of the Aegis family: [iris-model-router](https://github.com/debanjan0212/iris-model-router) (the model) ·
[aegis-connectors](https://github.com/debanjan0212/aegis-connectors) (the tools) ·
[aegis-guard](https://github.com/debanjan0212/aegis-guard) (the rules) ·
[clio-flight-recorder](https://github.com/debanjan0212/clio-flight-recorder) (the record).

## What holds even when the model is fooled

1. **The model only proposes.** Every tool call gets a verdict from the guard, in code, before anything is sent.
2. **A change stops the run.** It continues only when an admin of the same tenant says go to exactly that call. The go
   becomes a signed token; without it the change tool refuses.
3. **No record, no run.** Each step is written to the flight recorder first. If it cannot be written, the run stops.
4. **A planted order never reaches the model.** Lines the tools set aside stay in the record for people.
5. **The agent service signs in as itself.** It never passes your token on to the model router or the tools.
6. **It stops.** Eight model steps at most, five tool calls per step, ten minutes of waiting for a person.

## Try the whole thing on your laptop

Costs nothing: a local model, your own cluster, everything on your machine.

### Before you start

- Python 3.11 or newer, Docker, `kubectl` pointing at a cluster you may look at (kind from aegis-infra is fine).
- [Ollama](https://ollama.com) with one model pulled that can use tools.
- The four repositories cloned side by side, each with `make install` done in its own virtual environment:
  iris-model-router, clio-flight-recorder, aegis-connectors and this one.

### Do it

One terminal each:

```bash
cd iris-model-router    && make run MODEL=<the model you pulled>     # the model router, port 8080
cd clio-flight-recorder && make db && make run                       # the record, port 8081
kubectl proxy &  cd aegis-connectors && make run                     # the read tools, port 8082
cd aegis-agents         && make run                                  # this service, port 8083
```

Ask something:

```bash
curl -s localhost:8083/v1/asks -H 'content-type: application/json' \
  -d '{"question":"Is anything unhealthy in the kube-system namespace?"}'
# {"run_id":"r-..."}
```

### After

```bash
curl -s localhost:8081/v1/runs/<the run id>
```

- You see every step: `asked`, `model`, `tool_call`, `verdict`, `tool_result`, and at the end `answer`.
- `"intact": true` says nobody edited the record.
- With this setup nothing can be changed: no change tools are configured. Ask it to restart something and the verdict
  says the tool does not exist.

## Run it for the console (on a cluster)

### Before you start

- The other four services running, and Keycloak from aegis-deploy.
- A client in the identity provider for this service (default `aegis-agents`) with only "service accounts" switched on,
  and its client secret in a file.
- To allow changes: the **private** approval key in a file (see aegis-guard's README), the change copy of
  aegis-connectors, and a policy file that switches the change on for named namespaces.

### Do it

Start it with `python -m aegis_agents` and these settings:

| Setting | Meaning | Default |
|---|---|---|
| `IRIS_URL`, `CLIO_URL`, `CONNECTORS_READ_URL` | Where the model router, the record and the read tools are | this machine, ports 8080 to 8082 |
| `CONNECTORS_CHANGE_URL` | Where the change tools are. Leave empty and nothing can be changed | empty |
| `AEGIS_APPROVAL_PRIVATE_KEY_FILE` | The key that signs approvals. Needed when the line above is set | none |
| `AEGIS_POLICY` | The policy file. The same file the tools use | aegis-guard's default |
| `AEGIS_RISK_RULES` | The rules [janus-change-risk](https://github.com/debanjan0212/janus-change-risk) scores a change with | its default pack |
| `AEGIS_ISSUER`, `AEGIS_AUDIENCE`, `AEGIS_SERVICES` | Sign-in, the same in every Aegis service | empty issuer: this machine only |
| `AEGIS_JWKS_URL` | Where to fetch the sign-in keys from inside, when a pod cannot reach the address the tokens carry. Must be `https` | fetched from the issuer |
| `AEGIS_CLIENT_ID`, `AEGIS_CLIENT_SECRET_FILE` | This service's own sign-in | `aegis-agents`, none |
| `AEGIS_TOKEN_URL` | Where this service gets its own token from inside, when a pod cannot reach the issuer's public address. Must be `https` | found from the issuer |
| `AGENTS_MAX_STEPS`, `AGENTS_APPROVAL_MINUTES` | When to stop | `8`, `10` |
| `AGENTS_PORT` | Port to listen on | `8083` |

### After

| Call | Who may | What happens |
|---|---|---|
| `POST /v1/asks` with `{"question": "..."}` | `admin` or `read` | Answers 202 with the run id at once. Follow the run in clio |
| `POST /v1/runs/{id}/decision` with `{"fingerprint": "...", "go": true}` | `admin` of the same tenant | The waiting run continues, or ends on a no-go |

The fingerprint is in the run's `approval_wanted` step, next to the tool, the arguments, the risk and the checks.
Show those to the admin: they are approving exactly that.

The risk in that step comes from janus-change-risk: a level, a score out of 100 and the reasons, such as "only one copy
runs". The service looks up the facts itself. It reads the deployment's copies with the read tool (that look is in the
record under the name `janus`), counts the tenant's failed runs in the last hour from the flight recorder, and remembers
how often the same change was approved in the last hour. None of these facts comes from the model. The risk is advice for the
person. A low score still waits for them.

## The container image

The image is `ghcr.io/debanjan0212/aegis-agents:<version>`, for amd64 and arm64. It is built on a base with no shell and no
package manager, runs as user 65532, and needs no writable files, so run it with a read-only filesystem. A version is
published once, when it reaches `main`, and never replaced. To publish a new one, raise `version` in `pyproject.toml`.

```bash
make image      # builds aegis-agents:local on your machine (needs Docker)
```

Inside a container it listens on this machine only until `AEGIS_ISSUER` is set, which means nothing outside the
container can reach it. That is on purpose: without sign-in it must not be reachable.

## If something goes wrong

| What you see | Why | What to do |
|---|---|---|
| `cannot_record` when asking | The flight recorder is down or refused the step | Start clio. Nothing was run |
| The run ends with `the model router answered HTTP 503: 'local' is not set up` | Iris has no local model configured | Start iris with `make run MODEL=<name>` |
| The run ends with `the model router could not be reached` | Iris is not running where `IRIS_URL` says | Start it, or fix the address |
| The run ends with `stopped after 8 steps without an answer` | The model kept asking for tools | Try a model that handles tools better, or a narrower question |
| A `verdict` step says `refused: The tool exists` | The model asked for a tool that is not offered | Normal now and then. Often it means the model is too small |
| A `verdict` step says `refused: ... is a value this tool may use` | The policy does not allow that namespace | Change the policy file if it should |
| `nothing_waiting` when deciding | No run is waiting for exactly that fingerprint, in your tenant | Read the run again: it may have timed out or been decided |
| The run ends with `nobody answered in time` | Ten minutes passed with no decision | Ask again. Nothing was changed |
| `sign-in: the identity provider refused the agent service` in the log | Wrong client id or secret | Check the client in the identity provider and the secret file |

## Work on it

```bash
make check     # lint and 22 tests. Stand-ins for the model, the record and the tools listen on this machine
```

The prompt is a file, [`aegis_agents/prompts/ask.md`](aegis_agents/prompts/ask.md), reviewed like code.

## Not here yet

- **No real model has answered.** The loop is tested with a scripted model. A small local model may pick tools badly;
  how well each model does is what aegis-evals will measure.
- **Runs live in memory.** If the service restarts, runs in progress are lost and stay "running" in the record. One copy only.
- **Answers arrive whole**, not word by word. Steps appear in the record as they happen.
- **The other agents** from aegis-war-room (triage, planner, verifier and the rest) have not moved here yet.
- **A different person must approve.** Today the admin who asked may approve their own change.
- **The risk knows one kind of change.** Copies are looked up for a deployment restart only, and read from the text the
  read tool prints. If that text changes shape, the risk says "nobody checked" until this service follows.
- **The count of recent approvals is in memory.** A restart of the service forgets it.
