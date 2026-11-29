# Changelog

## Unreleased

- A container image, published to ghcr.io when a new version reaches `main`. Built from checksummed wheels only, on a base
  with no shell, not root, read-only.

## 0.1.0

- The Ask agent: `POST /v1/asks` starts a run, `POST /v1/runs/{id}/decision` gives an admin's go or no-go.
- Every tool call judged by aegis-guard before it is sent. Changes wait for a person and run with a signed approval.
- Every step recorded in the flight recorder before the next one. No record, no run.
- The service signs in as itself. Limits on steps, tool calls, waiting and runs at once.
