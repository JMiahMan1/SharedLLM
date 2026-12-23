# Curator Operator backend: chat, tools, and model-agnostic selection

Status: implemented (slice 4 + operator-chat backend of `docs/CURATOR_UI_WORKSPACES_PLAN.md`).
Code: `services/gateway/curator_operator.py` (core) and
`services/gateway/curator_operator_routes.py` (HTTP API), served by the
SharedLLM gateway.

This document is the API contract the Curator page UI chat slice consumes. It
describes the persistent **Curator Operator** chat, the orchestrator tool
schema with human-confirmation gates, the dynamic model-agnostic selection
policy, audit logging, and evaluation hooks.

Design rules this backend follows (from the plan's accepted decisions):

- **No hardcoded orchestrator model.** No model name, provider, or version is
  pinned in code, defaults, or tests. Models are discovered live from the
  configured local runtime and (when policy allows) remote providers, filtered
  by capability/health/context, and ranked by admin policy. Everywhere this doc
  shows a model name it is a placeholder such as `<model-id-from-catalog>`.
- **Human confirmation gates stay.** Read-only, planning, and drafting actions
  run automatically. Review accept/reject, merge/push, cancel, capacity
  changes, and model-policy changes require an explicit human decision that is
  recorded and audited.
- **Local-first, privacy-aware.** Local models are preferred; remote providers
  are only consulted when admin policy allows remote use and a provider API key
  is configured. Secrets, tokens, and server-specific hostnames never appear in
  responses, docs, or audit fields.

## Authentication and roles

All endpoints are **admin-gated** through the gateway's standard admin auth
(the same `_require_admin` check other gateway admin APIs use). Browsers never
receive the Curator service token; all Curator and workspace calls happen
server-side through the existing gateway seams.

## Error mapping

| Situation | Status | Body |
| --- | --- | --- |
| Caller-fixable request problem (`OperatorError`) | 400 | `{"detail": "<message>"}` |
| Confirmation required (`ConfirmationRequired`) | 409 | `{"detail": {"error": "confirmation_required", "confirmation": <record>}}` |
| No eligible model could serve the turn (`AllModelsFailedError`) | 503 | `{"detail": "<message>"}` |
| Anything else | 500 | `{"detail": "<message>"}` |

A 409 on a tool call carries the pending confirmation record; see
[Confirmation flow](#confirmation-flow).

## Data shapes

### Session

```json
{
  "id": "cops_<hex>",
  "title": "Curator operator",
  "created_by": "<username>",
  "created_at": 1765000000.0,
  "model_override": "<model-id-from-catalog>",
  "provider_override": "local"
}
```

`model_override`/`provider_override` are set only through
`POST /api/curator-operator/models/override` and must come from the live
eligible list. Sessions and messages are durable in Redis with a 30-day TTL
(messages are capped at the newest 500 per session).

### Message

```json
{
  "id": "msg_<hex>",
  "session_id": "cops_<hex>",
  "role": "user | assistant",
  "content": "...",
  "delivery": "queue | steer | follow_up",
  "ts": 1765000000.0,
  "meta": {}
}
```

Assistant messages produced by a turn carry model-resolution metadata in
`meta`: `resolved_model`, `resolved_provider`, `selection_reason`,
`context_window`, and `fallbacks` (each fallback: model, provider, error).

### Confirmation record

```json
{
  "id": "cfrm_<hex>",
  "tool_name": "curator.cancel_job",
  "args_json": "{\"job_id\":\"job_123\"}",
  "args_sha256": "<sha256 of canonical JSON args>",
  "user": "<username>",
  "session_id": "cops_<hex>",
  "reason": "",
  "status": "pending | approved | rejected",
  "created_at": 1765000000.0,
  "decided_at": 1765000001.0,
  "decided_by": "<username>",
  "decision_note": ""
}
```

Records expire after 24 hours. `decided_at`/`decided_by`/`decision_note` are
present only after a decision.

### Model candidate

```json
{
  "name": "<model-id-from-catalog>",
  "provider": "local | <cloud-provider-key>",
  "privacy": "local | remote",
  "context_window": 32768,
  "tool_calling": true,
  "health": "ready | unreachable | unknown",
  "latency_ms": 12.5,
  "source": "local_catalog | cloud_catalog:<provider-key>"
}
```

`source` is a provenance label, never a URL. `context_window` 0 means the
runtime did not report one.

## Endpoints

### Sessions and messages

| Endpoint | Purpose |
| --- | --- |
| `GET /api/curator-operator/session` | Return the latest operator session, creating one when none exists. Response: `{"session": <session>}`. |
| `GET /api/curator-operator/chats?limit=50` | List operator chat sessions, newest first (`limit` 1–200). Response: `{"chats": [<session>, ...]}`. |
| `GET /api/curator-operator/chats/{session_id}/messages?limit=50&before=<ts>` | Paged message history, newest last. `before` returns only messages older than the timestamp. Response: `{"messages": [<message>, ...]}`. |
| `POST /api/curator-operator/chats/{session_id}/messages` | Append a user message. Body: `{"content": "...", "delivery": "queue" \| "steer" \| "follow_up"}` (default `queue`; invalid values normalize to `queue`). Response: `{"message": <message>}`. |

### Models: live discovery, policy, per-session override

| Endpoint | Purpose |
| --- | --- |
| `GET /api/curator-operator/models?session_id=` | Live discovery plus resolution. Response: `{"discovered": [<candidate>, ...], "eligible": [<candidate>, ...], "policy": <policy>, "resolved": "<model-id-from-catalog>", "selection_reason": "session_override \| admin_default \| auto_rank \| no_eligible_models"}`. `eligible` is the ranked fallback chain. |
| `POST /api/curator-operator/models/override` | Bind a per-session override. Body: `{"session_id": "...", "model": "<model-id-from-catalog>", "provider": ""}`. The model must appear in the live eligible list (400 otherwise); `provider` is optional and resolved from the catalog. Response: `{"session": <session>}`. |

Selection chain semantics: a session override wins if it is still in the
eligible list; otherwise the admin default; otherwise the ranked order. An
override/default that is no longer eligible is silently ignored and the reason
falls through to `auto_rank`. Ranking is local-first, then the admin
preference order, then larger context, then lower latency, then name.

### Tools

| Endpoint | Purpose |
| --- | --- |
| `GET /api/curator-operator/tools` | Tool schema with the effective per-tool policy. Response: `{"tools": [{"name", "description", "policy", "args", "required"}, ...]}`. |
| `POST /api/curator-operator/tools/{tool_name}` | Execute one tool call. Body: `{"args": {...}, "session_id": "", "model": "", "provider": ""}` (`model`/`provider` are recorded in the audit log, not forced). Response: `{"ok": bool, "status": "...", "tool": "...", "policy": "...", "data": {...}, "confirmation_id": ""}`. A confirm-policy tool without a valid approved confirmation returns 409 and creates/returns the pending record. |

### Confirmations

| Endpoint | Purpose |
| --- | --- |
| `POST /api/curator-operator/confirmations` | Pre-create a pending confirmation so a human can review before execution. Body: `{"tool_name": "...", "args": {...}, "session_id": "", "reason": ""}`. Response: `{"confirmation": <record>}`. |
| `GET /api/curator-operator/confirmations?status=` | List confirmation records, newest first; optional `status` filter (`pending`/`approved`/`rejected`). Response: `{"confirmations": [<record>, ...]}`. |
| `POST /api/curator-operator/confirmations/{confirmation_id}/decision` | Record the human decision. Body: `{"decision": "approved" \| "rejected", "note": ""}`. Response: `{"confirmation": <record>}`. Only pending records can be decided; expiry yields 400. |

### Turns

| Endpoint | Purpose |
| --- | --- |
| `POST /api/curator-operator/turn` | Run one operator chat turn with dynamic model selection and fallback. Body: `{"session_id": "cops_<hex>", "prompt": "..."}`. Response: `{"message": <assistant message>, "resolved_model": "<model-id-from-catalog>", "resolved_provider": "...", "selection_reason": "...", "fallbacks": [{"model", "provider", "error"}, ...]}`. Appends the user prompt and the assistant reply to the session; the assistant message meta records the resolved model/provider, reason, context window, and every fallback that was tried. |

## Tool schema and policies

Every tool call is audited with the calling user, session, model/provider
(recalled from the caller), a SHA-256 hash of the arguments, a redacted
argument summary (long text fields collapse to `<N chars>`), the outcome, and
the confirmation state.

Policy classes: `read_only`, `draft`, `create` execute automatically;
`confirm` requires a recorded human decision.

| Tool | Policy | Required args |
| --- | --- | --- |
| `curator.list_jobs` | read_only | — (`limit` optional, 1–50) |
| `curator.inspect_job` | read_only | `job_id` |
| `curator.read_events` | read_only | `job_id` (`after`, `limit` optional) |
| `curator.subscribe_job` | create | `job_id` |
| `curator.create_worktree` | create | `name` (`base_ref` optional) |
| `curator.submit_job` | create | `worktree`, `brief` (`kind`, `priority` optional) |
| `curator.read_progress` | read_only | `job_id` |
| `curator.send_session_message` | create | `session_id`, `worktree`, `text` (`delivery` optional) |
| `curator.create_reminder` | create | `text` (`job_id`, `due_at` optional) |
| `workspace.update_todo` | draft | `job_id`, `content` (`expected_sha256` optional) |
| `workspace.write_progress` | draft | `job_id`, `content` (`expected_sha256` optional) |
| `curator.draft_review` | draft | `job_id` (`summary` optional) |
| `curator.review_decision` | **confirm** | `job_id`, `decision` (`note` optional) |
| `curator.merge_push` | **confirm** | `workspace_id`, `branch` (`remote` optional) |
| `curator.cancel_job` | **confirm** | `job_id` |
| `curator.capacity_change` | **confirm** | `max_parallel_jobs` |
| `curator.model_policy_change` | **confirm** | any of `default_model`, `model_order`, `allow_remote`, `min_context`, `require_confirmation` |

Notes:

- `curator.submit_job` refuses private/sensitive briefs deterministically
  before anything is submitted; worktrees must exist first
  (`curator.create_worktree`); kinds are the Curator job kinds.
- `curator.draft_review` never posts anything — it builds a draft record for a
  human to act on through `curator.review_decision`.
- `workspace.*` tools write the Workspaces artifacts
  `curator/run-<job_id>/TODO.md` and `curator/run-<job_id>/progress.md` with
  conflict-checked writes (`expected_sha256`).
- `curator.capacity_change` and `curator.model_policy_change` update the
  runtime policy store (below); they are the only writers of it.

## Confirmation flow

1. A confirm-policy tool call without a `confirmation_id` in its args creates
   a pending confirmation record and returns **409** with the record.
2. A human reviews it (`GET /api/curator-operator/confirmations`) and records
   a decision (`POST .../decision` with `approved` or `rejected`).
3. The caller retries the tool call with `"confirmation_id": "<cfrm_...>"`
   added to `args`. Execution proceeds only when the record is **approved**,
   belongs to the same tool, and the argument hash matches (the hash covers
   the args without `confirmation_id`). Any mismatch is a 400 — a
   confirmation never authorizes different arguments.
4. Confirmations can also be pre-created with
   `POST /api/curator-operator/confirmations` (e.g. the UI shows the planned
   action before the model asks for it).

Every created and decided record is audited and emits an evaluation hook.

## Model policy contract

Effective policy = admin settings (base) merged with the runtime policy store
(overrides written only by the human-confirmed policy tools).

| Policy key | Admin setting key | Default | Meaning |
| --- | --- | --- | --- |
| `default_model` | `curator_operator_default_model` | `""` | Preferred model name, exactly as the live catalog lists it; ignored when not currently eligible. |
| `model_order` | `curator_operator_model_order` | `[]` | Comma-separated preference order applied after the local-first rule. |
| `allow_remote` | `curator_operator_allow_remote` | `false` | Whether remote providers may be discovered/used at all. |
| `min_context` | `curator_operator_min_context` | `0` | Minimum context window for eligibility. |
| `require_confirmation` | `curator_operator_require_confirmation` | `[]` | Comma-separated extra tools to gate with human confirmation. |
| `max_parallel_jobs` | `curator_operator_max_parallel_jobs` | `2` | Operator job concurrency policy (changed via `curator.capacity_change`). |

Discovery rules:

- Local models come from the configured local runtime (`llm_local_url`
  setting): the model list plus per-model details (capabilities, context
  window) are read live — nothing about models is baked into this service.
- Remote providers are consulted only when `allow_remote` is true and the
  provider has a configured API key; each provider's model list is fetched
  live.
- Eligibility filtering drops unreachable models, models without tool calling
  (the orchestrator is tool-driven), and models below `min_context`.
- Every turn logs the resolved model/provider (audit event plus assistant
  message meta) and falls back to the next eligible model on failure.

## Audit events and evaluation hooks

Audit events (all under the gateway origin, service `curator_operator`):

| Event | Emitted when |
| --- | --- |
| `curator_operator.session_created` | A new operator session is created. |
| `curator_operator.session_model_override` | A per-session model override is bound. |
| `curator_operator.model_resolution` | A turn succeeds; records the answering model/provider, selection reason, full chain, and fallbacks. |
| `curator_operator.model_fallback` | A candidate model failed and the chain moved on. |
| `curator_operator.tool_call` | Every tool call: user, tool, session, model/provider, args hash, redacted args summary, outcome (`ok`/`error`/`confirmation_required`), confirmation state. |
| `curator_operator.confirmation_created` | A pending confirmation record is created. |
| `curator_operator.confirmation_decided` | A human approves or rejects a confirmation. |

Evaluation hooks (in-process, for pilot evaluation of routing and tool
results): kinds `model_routing`, `model_fallback`, `tool_result`,
`confirmation_created`, `confirmation_decision`. Hooks never raise into the
caller.

## Tests

- `services/gateway/tests/test_curator_operator_models.py` — discovery,
  filtering, ranking, chain resolution, policy merge (synthetic fixtures, no
  network).
- `services/gateway/tests/test_curator_operator_tools.py` — tool schema,
  confirmation gating, executors, chat store, worktree validation.
- `services/gateway/tests/test_curator_operator_audit.py` — audit ordering,
  fallback logging, confirmation auditing, evaluation hooks.
- `services/gateway/tests/test_curator_operator_no_hardcoded_models.py` —
  source scans proving no model family/name appears in production code and
  that selection works purely from injected candidates.

## Relation to code review

Human code review for Curator-linked workspace runs (diff, comments, verdict,
and in-place file edits) is exposed through the workspace-scoped gateway
surface described in `docs/CURATOR_UI_WORKSPACES_PLAN.md`. Those routes follow
the same safety rules: server-side Curator access only, admin-gated writes with
the signed-in user recorded as author, generic upstream errors, and stale-head
conflicts surfaced to the client instead of overwriting work.
