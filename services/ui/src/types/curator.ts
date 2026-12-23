/** Types for the Curator Operator and Workspace Curator panel UI. */

export type CuratorDelivery = 'queue' | 'steer' | 'follow_up';

export interface CuratorOperatorSession {
  id: string;
  title?: string;
  created_by?: string;
  created_at?: number;
  model_override?: string;
  provider_override?: string;
}

export interface CuratorOperatorMessage {
  id: string;
  session_id: string;
  role: 'user' | 'assistant' | string;
  content: string;
  delivery?: CuratorDelivery | string;
  ts?: number;
  meta?: {
    user?: string;
    resolved_model?: string;
    resolved_provider?: string;
    selection_reason?: string;
    context_window?: number;
    fallbacks?: Array<{ model?: string; provider?: string; error?: string }>;
    [key: string]: unknown;
  };
}

export interface CuratorModelCandidate {
  name: string;
  provider: string;
  privacy?: string;
  context_window?: number;
  tool_calling?: boolean;
  health?: string;
  latency_ms?: number | null;
  source?: string;
}

export interface CuratorModelPolicy {
  default_model?: string;
  model_order?: string[];
  allow_remote?: boolean;
  min_context?: number;
  require_confirmation?: string[];
  max_parallel_jobs?: number;
  [key: string]: unknown;
}

export interface CuratorModelsResponse {
  discovered: CuratorModelCandidate[];
  eligible: CuratorModelCandidate[];
  policy: CuratorModelPolicy;
  resolved: string;
  selection_reason: string;
}

export interface CuratorConfirmation {
  id: string;
  tool_name: string;
  args_json?: string;
  args_sha256?: string;
  user?: string;
  session_id?: string;
  reason?: string;
  status: 'pending' | 'approved' | 'rejected' | string;
  created_at?: number;
  decided_at?: number;
  decided_by?: string;
  decision_note?: string;
}

export interface CuratorToolSpec {
  name: string;
  description: string;
  policy: string;
  args: Record<string, string>;
  required: string[];
}

export interface CuratorTurnResponse {
  message: CuratorOperatorMessage;
  resolved_model: string;
  resolved_provider: string;
  selection_reason: string;
  fallbacks: Array<{ model?: string; provider?: string; error?: string }>;
}

export interface CuratorWorkspaceLink {
  job_id: string;
  workspace_id?: string;
  linked_by?: string;
  linked_at?: string;
  last_synced_at?: string;
  last_sync_status?: string;
  last_sync_detail?: string;
  [key: string]: unknown;
}

export interface CuratorWorkspaceArtifacts {
  run: Record<string, unknown> | null;
  todo: string | null;
  progress: string | null;
  paths?: Record<string, string>;
}

export interface CuratorJobDetail {
  job: Record<string, unknown>;
  recent_events: Array<{ sequence?: number; type?: string; summary?: string; [key: string]: unknown }>;
}

/** Curator code review types (new API contract) */

export type CuratorVerdict = 'approve' | 'send_back' | 'disapprove' | 'comment';

export interface CuratorReview {
  job_id: string;
  title: string;
  state: string;
  kind: string;
  branch: string;
  repo: string;
  why: string;
  question: string;
  files_changed: number;
  additions: number;
  deletions: number;
  head_sha: string;
  updated_at: string;
  rounds: number;
  ai_verdict?: string;
  [key: string]: unknown;
}

export interface CuratorReviewsResponse {
  reviews: CuratorReview[];
  total: number;
}

export interface CuratorDiffFile {
  path: string;
  old_path?: string;
  status: 'added' | 'modified' | 'deleted' | 'renamed' | 'binary';
  additions: number;
  deletions: number;
  generated?: boolean;
  too_large?: boolean;
}

export interface CuratorDiffHunkLine {
  type: 'context' | 'add' | 'del';
  old: number | null;
  new: number | null;
  text: string;
}

export interface CuratorDiffHunk {
  header: string;
  old_start: number;
  old_lines: number;
  new_start: number;
  new_lines: number;
  lines: CuratorDiffHunkLine[];
}

export interface CuratorDiffResponse {
  job_id: string;
  title: string;
  brief: string;
  base_sha: string;
  head_sha: string;
  commits: Array<{ sha: string; subject: string; author: string; at: string }>;
  files: CuratorDiffFile[];
  totals: { files: number; additions: number; deletions: number };
  uncommitted: boolean;
}

export interface CuratorFileDiffResponse {
  path: string;
  old_path?: string;
  status: string;
  hunks: CuratorDiffHunk[];
  too_large: boolean;
  binary: boolean;
  next_hunk?: number;
}

export interface CuratorLinesResponse {
  lines: Array<{ n: number; text: string }>;
}

export interface CuratorComment {
  id: string;
  path: string;
  side: 'old' | 'new';
  line: number | null;
  start_line: number | null;
  body: string;
  author: string;
  author_kind: 'person' | 'ai';
  severity: 'high' | 'medium' | 'low' | null;
  head_sha: string;
  outdated: boolean;
  resolved: boolean;
  created_at: string;
  draft?: boolean;
  suggestion?: string;
  [key: string]: unknown;
}

export interface CuratorCommentsResponse {
  comments: CuratorComment[];
}

export interface CuratorPostCommentRequest {
  path: string;
  side?: 'old' | 'new';
  line?: number | null;
  start_line?: number | null;
  body: string;
  head_sha: string;
  author?: string;
  suggestion?: string;
}

export interface CuratorPostCommentResponse {
  id: string;
  path: string;
  side: 'old' | 'new';
  line: number | null;
  start_line: number | null;
  body: string;
  author: string;
  author_kind: 'person' | 'ai';
  head_sha: string;
  draft: boolean;
  created_at: string;
}

export interface CuratorPatchCommentRequest {
  body?: string;
  resolved?: boolean;
}

export interface CuratorFileContentResponse {
  path: string;
  content: string;
  blob_sha: string;
  head_sha: string;
  eol: string;
  final_newline: boolean;
  size: number;
}

export interface CuratorEditFile {
  path: string;
  content: string | null;
  blob_sha: string;
  new_path?: string;
}

export interface CuratorPostEditsRequest {
  files: CuratorEditFile[];
  message: string;
  head_sha: string;
  author?: string;
  idempotency_key: string;
}

export interface CuratorPostEditsResponse {
  head_sha: string;
  commit: string;
  files_changed: number;
  warnings?: Array<{ path: string; line: number; text: string }>;
}

export interface CuratorPostVerdictRequest {
  verdict: CuratorVerdict;
  body: string;
  head_sha: string;
  author?: string;
  idempotency_key: string;
  comments?: CuratorPostCommentRequest[];
}

export interface CuratorPostVerdictResponse {
  decision: string;
  job_id: string;
  head_sha: string;
  [key: string]: unknown;
}

// Type aliases for convenience in components
export type CuratorDiff = CuratorDiffResponse;
export type CuratorFileDiff = CuratorFileDiffResponse;
export type CuratorVerdictRequest = CuratorPostVerdictRequest;
export type CuratorFileContent = CuratorFileContentResponse;
export type CuratorEditsRequest = CuratorPostEditsRequest;
