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
