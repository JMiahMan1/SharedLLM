import { afterEach, describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import GameShortcutButton from './GameShortcutButton';
import type { GameShortcutTarget } from '../../plugins/gameShortcut';
import type { ChatShortcutPluginInterface, ChatShortcutRequest } from '../../plugins/chatShortcut';

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

function stubShortcutPlugin() {
  const pinned: ChatShortcutRequest[] = [];
  const plugin: ChatShortcutPluginInterface = {
    supported: vi.fn(async () => ({ supported: true })),
    pin: vi.fn(async () => ({ requested: true, updated: false })),
    pinIcon: vi.fn(async (request: ChatShortcutRequest) => {
      pinned.push(request);
      return { requested: true, updated: false };
    }),
    disable: vi.fn(async () => undefined),
  };
  window.__jarvisChatShortcutMock = plugin;
  return { pinned };
}

function renderIt(game: GameShortcutTarget) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <GameShortcutButton game={game} />
    </QueryClientProvider>,
  );
}

const game: GameShortcutTarget = {
  slug: 'family-cloud-hop',
  title: 'Cloud Hop',
  emoji: '☁️',
  art: { from: '#123456', to: '#654321' },
};

afterEach(() => {
  delete window.__jarvisChatShortcutMock;
});

describe('GameShortcutButton', () => {
  it('shows a prominent icon and label button on Android', async () => {
    stubShortcutPlugin();
    renderIt(game);
    const button = await screen.findByTestId('game-shortcut-family-cloud-hop');
    expect(button).toBeInTheDocument();
    expect(button).toHaveTextContent('Add to home screen');
    expect(button.className).toContain('min-h-11');
    expect(button).toBeEnabled();
  });

  it('pins the game request with its emoji, monogram and colour, then toasts', async () => {
    const { pinned } = stubShortcutPlugin();
    renderIt(game);
    fireEvent.click(await screen.findByTestId('game-shortcut-family-cloud-hop'));
    await waitFor(() => expect(pinned).toHaveLength(1));
    expect(pinned[0]).toMatchObject({
      id: 'game:family-cloud-hop',
      label: 'Cloud Hop',
      path: '/family?tab=games&play=family-cloud-hop',
      color: '#123456',
      monogram: 'CH',
      emoji: '☁️',
    });
    expect(toast.success).toHaveBeenCalledWith('Added to your home screen');
  });

  it('sends an empty emoji for games without one', async () => {
    const { pinned } = stubShortcutPlugin();
    renderIt({ slug: 'family-petal-swap', title: 'Petal Swap', art: { from: '#831843', to: '#4C1D95' } });
    fireEvent.click(await screen.findByTestId('game-shortcut-family-petal-swap'));
    await waitFor(() => expect(pinned).toHaveLength(1));
    expect(pinned[0].emoji).toBe('');
    expect(pinned[0].monogram).toBe('PS');
  });

  it('shows no button without the plugin (web and iOS)', async () => {
    renderIt(game);
    expect(screen.queryByTestId('game-shortcut-family-cloud-hop')).not.toBeInTheDocument();
  });
});
