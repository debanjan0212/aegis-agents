# Changelog

## 0.2.0

- The `approval_wanted` step now carries the risk from janus-change-risk: `risk` (low, medium, high), `score` and
  `reasons`. Before, `risk` was the fixed word from the policy file.
- The service looks up the facts for it: the deployment's copies with the read tool (recorded with the actor `janus`),
  failed runs in the last hour from the flight recorder, and how often the same change was approved in the last hour.
- New setting `AEGIS_RISK_RULES`. New dependency `tzdata`, and janus-change-risk pinned by commit.
- A container image, published to ghcr.io when a new version reaches `main`. Built from checksummed wheels only, on a base
  with no shell, not root, read-only.

## 0.1.0

- The Ask agent: `POST /v1/asks` starts a run, `POST /v1/runs/{id}/decision` gives an admin's go or no-go.
- Every tool call judged by aegis-guard before it is sent. Changes wait for a person and run with a signed approval.
- Every step recorded in the flight recorder before the next one. No record, no run.
- The service signs in as itself. Limits on steps, tool calls, waiting and runs at once.
