# Curator UI chat, Workspaces TODOs, and model-agnostic orchestrator

Status: approved design, implementation in slices (2026-12-20).

> Slice 3 backend (Workspaces artifacts and sync) is implemented in the gateway:
> artifact contract, link registry, event-driven sync worker, and the
> `/api/curator-workspace/*` routes (see "Slice 3 backend - implementation"
> below).
>
> Slice 2/3 UI is implemented (2026-12-21): an admin-gated Curator Operator page
> (`/curator`, also reachable from navigation) provides operator chat over the
> gateway operator endpoints, a live model selector backed by
> `/api/curator-operator/models`, human confirmation approve/reject controls,
> and a per-job view. Workspaces includes a Curator runs panel (Studio and
> Artifacts views) for linked runs, artifact/TODO/progress viewing, sync/link
> controls, and admin TODO/comment flow-back into the operator session.

## Goal

Make Curator usable without logging into OpenCode directly:

1. Chat with any running or finished Curator job session from the Curator page.
2. Keep one persistent **Curator Operator** session for coordinating jobs and
   reviews, backed by whichever eligible SharedLLM model is currently selected.
3. Connect Curator to **Workspaces** so jobs publish structured progress, TODOs,
   blockers, commits, and review status as workspace artifacts.
4. Keep Curator's execution state authoritative while Workspaces edits and
   comments can flow back to the operator session.

## Accepted decisions

1. **Both chat surfaces ship.** Per-job chat in the Curator page and one shared
   persistent Curator Operator chat session. One shared parent/admin operator
   session comes first; per-job chats are opened from jobs and linked from
   Workspaces.
2. **Curator DB is canonical.** Workspaces holds a synchronized, versioned
   artifact view of a Curator run. TODO edits and comments in Workspaces flow
   back to the operator/job session; execution fields such as state, provider,
   branch, commits, and review are written by Curator only.
3. **No hardcoded orchestrator model.** A model version is never pinned in code,
   defaults, or docs as the orchestrator. Qwen4 is only an example of a capable
   local model. The orchestrator selects from SharedLLM's configured model
   catalog/settings (local first, admin policy for remote/free routes) using
   live capability and health data: tool calling, context size, latency,
   privacy class, and availability. Admins set policy/defaults; users can
   override per session from the live eligible-model list. Every session and
   message logs the resolved model/provider and falls back on failure.
4. **Human confirmation gates stay.** Creating/listing/inspecting jobs,
   subscribing to events, and drafting progress/TODO updates can be automated
   once the tool policy is verified. Review accept/reject, merge, push, deploy,
   cancel, capacity changes, and model-policy changes require explicit human
   confirmation.
5. **Workspaces contracts are model-neutral.** Artifacts record resolved model
   and provider as metadata, never assume a specific model or version.

## Architecture

### 1. Curator session/chat backend

Curator already has durable job events, reminders, job subscriptions, and
OpenCode synthetic-message injection (`/api/session/{session_id}/synthetic`).
The chat backend builds on those instead of creating another message store:

- Authenticated, role-gated API (served by the Curator backend and proxied by
  the SharedLLM gateway where needed). Browsers never receive `CURATOR_TOKEN`;
  tokens and credentials stay server-side.
- Endpoints for:
  - listing chats/sessions (per job and the shared operator session);
  - reading persisted messages/reminders, job events, progress digests, and
    review/decision records;
  - sending a message with delivery mode `queue`, `steer`, or `follow_up`
    (OpenCode maps `follow_up` to `queue`);
  - streaming new messages/events (SSE or WebSocket);
  - creating the operator session, attaching a job to a workspace, and
    triggering review/reconcile actions with confirmation and audit.
- Reuses Curator's reminders/subscriptions outbox and idempotency keys. Chat
  history should be durable and paged; UI rendering sanitizes Markdown/HTML and
  never exposes secrets from logs or events.
- Audit events cover message sends, session creation, model selection,
  cancellation, and high-impact actions.

### 2. Curator UI chat

#### Per-job chat

- Opened from a job row/drawer: conversation, progress timeline (job started,
  attempts, commits, fallbacks, AI review, terminal state), review status,
  changed files/summary, and links to Workspaces/TODO artifacts.
- Composer with send-to-session delivery mode; pause/cancel, accept/reject,
  and reconcile actions with confirmation.
- Shows the active worker model/provider and whether the job is waiting on a
  provider or worktree gate.

#### Curator Operator session

- Persistent shared session for creating worktrees, submitting jobs,
  subscribing to events, and coordinating reviews across jobs.
- Model selector populated from the live SharedLLM model catalog/settings:
  shows eligible local/remote models, capability tags, active model/fallback,
  and admin-configured policy; no hardcoded model name.
- Supports one shared parent/admin operator session first, plus per-job chats.
- Mobile-first composer, loading/empty/error states, clear confirmation dialogs
  for high-impact actions.

### 3. Workspaces artifact contract

A Curator run linked to a workspace publishes files under a deterministic
artifact path, for example `curator/run-<job_id>/`:

- `run.json` — structured snapshot: job ID, workspace ID, state, resolved
  provider/model, worktree/branch, base/commit SHAs, timestamps, plan, TODOs,
  blockers, review verdict, last processed event sequence, links.
- `TODO.md` — human-editable checklist with status, owner, acceptance criteria,
  and next steps.
- `progress.md` — chronological digest of job events and operator notes.

Rules:

- Curator execution fields are written only by the sync worker; TODO status,
  notes, and comments may be edited from Workspaces and flow back to the
  operator session as a source comment (not as a direct execution mutation).
- Content is sanitized: no credentials, tokens, household values, or internal
  host/path details. Artifacts respect existing Workspaces roles/permissions.
- Sync is event-driven from Curator job subscriptions and idempotent by
  `(job_id, event_sequence)`. Job submissions accept `workspace_id` and an
  artifact path; artifacts are versioned and can be archived with the run.
- Workspaces shows a Curator panel with linked jobs, live status, TODO/progress
  files, an attached chat composer, and review actions using the same backend
  session/auth contract.

#### Human code review (gateway + Workspaces UI)

The gateway exposes a workspace-scoped review surface that proxies the Curator
review contract (the gateway is the only component that holds Curator
credentials; browsers never see them). All review routes live under the
workspace namespace and are scoped to a workspace that is linked to the job.

- Reading (review list, diff, file diff, context lines, comments, file
  content) requires an authenticated user with access to the linked workspace.
- Writing (comment create/update/delete, verdict, file edits) requires an
  admin; the author is taken from the signed-in user on the server.
- Upstream failures return a generic error; Curator addresses and tokens never
  reach a browser. A stale-head conflict is passed through so the client can
  show both versions. When a Curator deployment does not expose the review
  endpoints, the gateway answers that the feature is not available rather than
  crashing.

The reviewer is offered four explicit choices: **Approve**, **Change code
myself**, **Send back to AI**, and **Disapprove**. Publishing draft comments
without choosing a verdict remains available as a separate non-verdict action.

- **Approve** records an accepted review decision for the current head; it does
  not merge, push, or deploy.
- **Send back to AI** records a review and queues a fix-up run that carries the
  original brief together with the reviewer's message and unresolved comments
  (including any suggested replacement text for commented lines). It requires a
  message, a comment, or a suggestion.
- **Disapprove** records a rejected decision with a reason and closes the run;
  the branch and commits are kept.
- **Change code myself** opens a tracked file in an in-place editor, lets the
  reviewer stage edits across several files, shows a local diff before saving,
  and saves them as a single commit on the job branch. Conflicts (moved head,
  moved file, running job, or uncommitted work in the same file) are reported
  back so nothing is overwritten.

The Workspaces UI surfaces this as a review view inside the Curator panel and
as a full-screen review route, with a file list, unified and side-by-side diff,
line comments, AI findings shown in place, and responsive layouts for phone,
tablet, and desktop.

#### Slice 3 backend - implementation

Implemented in the SharedLLM gateway (the only service configured with
`CURATOR_URL`/`CURATOR_TOKEN`; browsers never see either):

- `services/gateway/curator_workspace_artifacts.py` — the pure, versioned
  artifact contract (`ARTIFACT_CONTRACT_VERSION`): deterministic
  `run.json`/`TODO.md`/`progress.md` renderers, sanitization (credential
  shapes, absolute paths, and URLs redacted; worktrees reduced to base names;
  the brief referenced by SHA only), and the TODO merge rules that preserve
  Workspaces-side checkbox states (stable `curator-item` markers) and the
  free-form `## Notes` section across syncs.
- `services/gateway/curator_workspace_sync.py` — the sync worker. Reads Curator
  job + event history through the existing `harness_bridge` Curator client,
  writes only changed artifacts through the existing workspace file API
  (progress -> TODO -> run.json, so the cursor-bearing `run.json` is the commit
  marker), with expected-sha256 compare-and-swap and one conflict retry. The
  sync cursor (`last_event_sequence`) lives in `run.json`, so repeated syncs
  are idempotent and a lost index can never duplicate or lose events. The
  per-workspace link registry is `curator/links.json` (authoritative); a
  best-effort Redis index (`curator_workspace:links`) only accelerates the
  periodic sweep. Curator being unconfigured/offline/erroring yields a
  structured result and leaves artifacts untouched.
- `services/gateway/curator_workspace_routes.py` — `/api/curator-workspace/*`:
  - `POST /links` (admin) — link a job to a workspace and run the initial sync;
  - `DELETE /links` (admin) — unlink (artifacts remain in the workspace);
  - `GET /links` (workspace access) — list linked jobs;
  - `GET /artifacts`, `GET /todo`, `GET /progress` (workspace access) — read
    the synced view;
  - `POST /sync` (admin) — on-demand refresh of one workspace or one job.
  Linking requires the workspace to be `privacy="dev"` and not nextcloud-synced
  (the same gate Curator offloading already uses); artifact reads are limited
  to users whose workspace listing includes the workspace. Upstream failures
  are answered generically; no Curator URL, token, or raw error body reaches a
  browser. Periodic freshness is a gateway lifespan loop
  (`CURATOR_ARTIFACT_SYNC_INTERVAL_S`, seconds; `<=0` disables it).

### 4. Model-agnostic orchestrator pilot

Implemented as the Curator Operator backend: see
`docs/CURATOR_OPERATOR_BACKEND.md` for the API contract (chat endpoints, tool
schema, confirmation flow, model policy, audit events).

- Orchestrator runs inside SharedLLM's existing runtime/gateway and resolves
  its model dynamically from configured catalog/settings. Local models are
  preferred when policy allows; remote/free routes obey the household/admin
  privacy policy.
- Tool schema for the pilot:
  - `curator.list_jobs`, `curator.inspect_job`, `curator.subscribe_job`
  - `curator.create_worktree`, `curator.submit_job` (with confirmation policy)
  - `curator.read_events`, `curator.send_session_message`
  - `workspace.update_todo`, `workspace.write_progress`
  - `curator.draft_review` (human confirms before accept/reject/reconcile)
- Every tool call is audited with model/provider, arguments hash, result, and
  confirmation state. Failed tool calls or low-confidence routes fall back to
  the next eligible model or human; the pilot is evaluated on safe job
  creation, review accuracy, and no unintended mutations before expanding
  autonomy.

## Delivery slices

1. **Curator session/chat backend** — API contract, server-side auth proxy,
   durable chat listing/send/stream, delivery modes, audit, tests.
2. **Curator UI chat** — per-job chat drawer, operator tab, model selector
   from the live catalog, review/cancel/reconcile actions, responsive states.
3. **Workspaces artifacts and sync** — artifact schema, export/sync worker
   from Curator subscriptions, Workspaces panel, TODO/comments flow-back,
   tests and permissions. *Backend shipped* (artifact contract, link registry,
   event-driven sync worker, `/api/curator-workspace/*` routes, tests); the
   Workspaces UI panel and TODO/comment flow-back into the operator session
   remain.
4. **Orchestrator pilot** — dynamic model resolution, tool schema,
   confirmation gates, audit/evaluation, fallback; expand autonomy only after
   evaluation passes.

Each slice must respect: no hardcoded model IDs or household values, no
credentials/browser tokens, existing identity/roles and privacy boundaries,
public docs free of server-specific details, tests, and green CI.
