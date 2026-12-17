import type { ResolvedWorkspaceAskMode, WorkspaceAskMode } from '../../../types/api';

export interface AskModeMeta {
  id: WorkspaceAskMode;
  /** The full, readable harness name. */
  label: string;
  /** A short name for narrow screens where the full label would wrap. */
  shortLabel: string;
  /** One sentence: what this harness is for. */
  blurb: string;
  /** The capability line shown under the mode picker. */
  hint: string;
  /** Compact capability badges, shown only where there is room. */
  capabilities: string[];
  placeholder: string;
}

/**
 * The workspace-chat harnesses, in the order a person reads them.
 *
 * `auto` is first on purpose: it is the default, and it resolves server-side
 * from the shape of the message. The other three are the escape hatch, for when
 * the guess is wrong -- which it will be, because a keyword classifier cannot
 * tell "read the logs" (a systems task) from "what did Macduff say about
 * poverty" (a library question).
 */
export const ASK_MODES: AskModeMeta[] = [
  {
    id: 'auto',
    label: 'Auto',
    shortLabel: 'Auto',
    blurb: 'Pick the best harness from the message',
    hint: 'Auto picks Librarian, Single Task, or Raven Mission from what you asked.',
    capabilities: ['Picks a harness', 'Shows its choice'],
    placeholder: 'Ask something, or describe a task to run in this workspace...',
  },
  {
    id: 'librarian',
    label: 'Librarian',
    shortLabel: 'Library',
    blurb: 'Answer from your books, files and notes',
    hint: 'Library, retrieval and workspace tools, with visible thinking.',
    capabilities: ['Library', 'RAG', 'Workspace tools'],
    placeholder: 'Ask a question. Jarvis searches your library, Nextcloud and lessons first...',
  },
  {
    id: 'single_task',
    label: 'Single Task',
    shortLabel: 'Task',
    blurb: 'One job, a few tool steps, no retrieval',
    hint: 'Fast workspace tools with visible thinking; no library retrieval.',
    capabilities: ['Fast', 'Workspace tools', 'Thinking'],
    placeholder: 'Describe one job for the assistant...',
  },
  {
    id: 'raven',
    label: 'Raven Mission',
    shortLabel: 'Raven',
    blurb: 'Autonomous multi-step mission with lint/test verification',
    hint: 'Autonomous multi-step agent that verifies writes with lint and tests.',
    capabilities: ['Autonomous', 'Lint & tests', 'Background mission'],
    placeholder: 'Describe a task for Raven to run in this workspace...',
  },
  {
    id: 'curator',
    label: 'Alpaca Curator',
    shortLabel: 'Curator',
    blurb: 'Offload non-private dev/ops work via zero-secret Auth-Broker',
    hint: 'Runs on free hosted frontier models (dev workspaces only). Secrets never leave this server.',
    capabilities: ['Non-private only', 'Free hosted', 'Zero-secret broker'],
    placeholder: 'Describe a non-private coding, test, or ops job for Alpaca Curator...',
  },
];

export interface ChatSlashCommand {
  command: string;
  label: string;
  description: string;
  mode?: WorkspaceAskMode;
  template: string;
  devOnly?: boolean;
}

export const CHAT_SLASH_COMMANDS: ChatSlashCommand[] = [
  {
    command: '/curator',
    label: 'Curator Offload',
    description: 'Send non-private dev/ops work to Alpaca Curator (dev workspaces)',
    mode: 'curator',
    template: '',
    devOnly: true,
  },
  {
    command: '/raven',
    label: 'Raven Mission',
    description: 'Start a local autonomous multi-step engineering mission',
    mode: 'raven',
    template: '',
  },
  {
    command: '/library',
    label: 'Library & RAG',
    description: 'Search books, Bible, Nextcloud notes, and stored lessons',
    mode: 'librarian',
    template: '',
  },
  {
    command: '/task',
    label: 'Quick Task',
    description: 'Run one focused local workspace tool step',
    mode: 'single_task',
    template: '',
  },
  {
    command: '/tests',
    label: 'Run Tests & Fix',
    description: 'Run the test suite, diagnose failures, and verify green',
    mode: 'raven',
    template: 'Run the test suite in this workspace, diagnose any failures, fix them, and verify all tests pass.',
  },
  {
    command: '/git',
    label: 'Git Status & Review',
    description: 'Inspect git status, branch diff, and review changes',
    mode: 'single_task',
    template: 'Inspect git status and git diff in this workspace and summarize what changed plus any issues to fix.',
  },
  {
    command: '/studio',
    label: 'Studio Creator',
    description: 'Generate a slide deck, canvas game, image, or audio narration',
    mode: 'single_task',
    template: 'Use Studio tools to create ',
  },
  {
    command: '/esphome',
    label: 'ESPHome Device',
    description: 'Validate YAML config, diagnose logs, or prepare OTA flash',
    mode: 'single_task',
    template: 'Validate the ESPHome YAML configuration in this workspace and report any issues.',
  },
  {
    command: '/bible',
    label: 'Bible & Study',
    description: 'Read scripture, cross-references, or draft study notes locally',
    mode: 'librarian',
    template: 'Look up in scripture and my study notes: ',
  },
  {
    command: '/home',
    label: 'HomeHub Lookup',
    description: 'Check HomeHub sensors, devices, calendars, or automations',
    mode: 'librarian',
    template: 'Check HomeHub state for ',
  },
];

export const ASK_MODE_CHIPS: Record<ResolvedWorkspaceAskMode, string> = {
  librarian: 'bg-teal-500/15 text-teal-300 border-teal-500/40',
  single_task: 'bg-sky-500/15 text-sky-300 border-sky-500/40',
  raven: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/40',
  curator: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
};

export const RESOLVED_MODE_LABEL: Record<ResolvedWorkspaceAskMode, string> = {
  librarian: 'Librarian',
  single_task: 'Single Task',
  raven: 'Raven Mission',
  curator: 'Alpaca Curator',
};

export function askModeMeta(mode: WorkspaceAskMode): AskModeMeta {
  return ASK_MODES.find((m) => m.id === mode) ?? ASK_MODES[0];
}
