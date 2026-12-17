import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import WorkspaceIntegrationsPanel from './WorkspaceIntegrationsPanel';
import type { WorkspaceIntegrationsSnapshot } from '../../types/api';

const SNAPSHOT: WorkspaceIntegrationsSnapshot = {
  workspace_id: 'sharedllm-dev',
  alpaca: {
    status: 'online',
    proxy_url: 'http://192.168.2.43:11434',
    loaded_models: ['Qwen4-35B-A3B-UD-Q4_K_XL'],
    models: [
      { id: 'Qwen4-35B-A3B-UD-Q4_K_XL', loaded: true, context: 131072 },
      { id: 'Qwen3-30B-Q4_K_M', loaded: false, context: 32768 },
    ],
    gpu: { name: 'RTX 3070', vram_used_mb: 6700, vram_total_mb: 8188 },
  },
  curator: {
    status: 'online',
    configured: true,
    privacy: 'dev',
    enabled_for_workspace: true,
    auth_broker_ready: true,
    worktree: 'SharedLLM',
    jobs: [],
    workspace_jobs: [
      { id: 'job_abc', state: 'running', kind: 'backend_agentic', model: 'nvidia/z-ai/glm-5.3-flash' },
    ],
  },
  services: [
    {
      id: 'homehub',
      name: 'HomeHub & Echo Satellites',
      category: 'home',
      status: 'online',
      description: 'Devices and satellites',
      default_mode: 'single_task',
      prompt: 'Check HomeHub for ',
      route: '/devices',
    },
    {
      id: 'notes_nextcloud',
      name: 'Notes & Nextcloud',
      category: 'knowledge',
      status: 'ready',
      description: 'Pull household notes',
      default_mode: 'librarian',
      action: 'pull_notes',
    },
  ],
};

describe('WorkspaceIntegrationsPanel', () => {
  it('renders Alpaca GPU/models, Curator broker/jobs, and triggers service & model actions', async () => {
    const user = userEvent.setup();
    const onSelectModel = vi.fn();
    const onStartChat = vi.fn();
    const onServiceAction = vi.fn();

    render(
      <WorkspaceIntegrationsPanel
        workspaceId="sharedllm-dev"
        snapshot={SNAPSHOT}
        loading={false}
        selectedModel=""
        onSelectModel={onSelectModel}
        onRefresh={() => {}}
        onStartChat={onStartChat}
        onOpenSecrets={() => {}}
        onServiceAction={onServiceAction}
      />,
    );

    expect(screen.getByTestId('ws-alpaca-card')).toHaveTextContent('RTX 3070');
    expect(screen.getByTestId('ws-curator-card')).toHaveTextContent('Zero-Secret Auth-Broker ready');
    expect(screen.getByText('job_abc')).toBeInTheDocument();

    await user.selectOptions(screen.getByTestId('ws-alpaca-model-select'), 'Qwen4-35B-A3B-UD-Q4_K_XL');
    expect(onSelectModel).toHaveBeenCalledWith('Qwen4-35B-A3B-UD-Q4_K_XL');

    await user.click(screen.getByText('HomeHub & Echo Satellites'));
    expect(onStartChat).toHaveBeenCalledWith('Check HomeHub for ', 'single_task');

    await user.click(screen.getByText('Notes & Nextcloud'));
    expect(onServiceAction).toHaveBeenCalledWith('pull_notes');
  });
});
