import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import toast from 'react-hot-toast';
import GameShortcutAddAllButton from './GameShortcutAddAllButton';
import type {
  ChatShortcutPluginInterface,
  PinAllProgress,
  PinAllResult,
} from '../../plugins/chatShortcut';
import type { GameShortcutTarget } from '../../plugins/gameShortcut';

vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

const games: GameShortcutTarget[] = [
  { slug: 'family-cloud-hop', title: 'Cloud Hop', emoji: '☁️', art: { from: '#123456', to: '#654321' } },
  { slug: 'family-petal-swap', title: 'Petal Swap', art: { from: '#831843', to: '#4C1D95' } },
  { slug: 'family-orbit-guard', title: 'Orbit Guard' },
];

function renderIt(list: GameShortcutTarget[] = games) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <GameShortcutAddAllButton games={list} />
    </QueryClientProvider>,
  );
}

function stubPlugin(pinAll: ChatShortcutPluginInterface['pinAll']) {
  const plugin: ChatShortcutPluginInterface = {
    supported: vi.fn(async () => ({ supported: true })),
    pin: vi.fn(async () => ({ requested: true, updated: false })),
    pinAll,
    disable: vi.fn(async () => undefined),
  };
  window.__jarvisChatShortcutMock = plugin;
  return plugin;
}

afterEach(() => {
  delete window.__jarvisChatShortcutMock;
});

describe('GameShortcutAddAllButton', () => {
  it('asks for every shelf game in order with a 44px tap target', async () => {
    const asked: GameShortcutTarget[] = [];
    stubPlugin(async ({ games: rows }) => {
      asked.push(...rows.map((row) => ({ slug: row.slug, title: row.name })));
      return { total: rows.length, missing: rows.length, requested: rows.length, skipped: 0 };
    });
    renderIt();
    const button = await screen.findByTestId('game-shortcut-add-all');
    expect(button).toHaveTextContent('Add all games to home screen');
    expect(button.className).toContain('min-h-11');

    fireEvent.click(button);
    await waitFor(() => expect(asked.map((game) => game.slug)).toEqual([
      'family-cloud-hop',
      'family-petal-swap',
      'family-orbit-guard',
    ]));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith('Added 3 of 3 games to your home screen'),
    );
  });

  it('shows Adding 3 of 9... while the launcher asks for each icon', async () => {
    let finish: (result: PinAllResult) => void = () => undefined;
    const pending = new Promise<PinAllResult>((resolve) => {
      finish = resolve;
    });
    let progress: ((next: PinAllProgress) => void) | null = null;
    const plugin: ChatShortcutPluginInterface = {
      supported: vi.fn(async () => ({ supported: true })),
      pin: vi.fn(async () => ({ requested: false, updated: false })),
      pinAll: vi.fn(() => pending),
      addListener: vi.fn(async (_event, listener) => {
        progress = listener;
        return { remove: async () => undefined };
      }),
      disable: vi.fn(async () => undefined),
    };
    window.__jarvisChatShortcutMock = plugin;
    renderIt(Array.from({ length: 9 }, (_, i) => ({ slug: `game-${i}`, title: `Game ${i}` })));

    fireEvent.click(await screen.findByTestId('game-shortcut-add-all'));
    await waitFor(() => expect(progress).not.toBeNull());
    act(() => progress!({ done: 3, total: 9, label: 'Game 3' }));
    expect(await screen.findByText('Adding 3 of 9...')).toBeInTheDocument();

    await act(async () => finish({ total: 9, missing: 9, requested: 9, skipped: 0 }));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith('Added 9 of 9 games to your home screen'),
    );
    expect(screen.getByTestId('game-shortcut-add-all')).toHaveTextContent('Add all games to home screen');
  });

  it('says so when every game is already pinned', async () => {
    stubPlugin(async ({ games: rows }) => ({
      total: rows.length,
      missing: 0,
      requested: 0,
      skipped: rows.length,
    }));
    renderIt();
    fireEvent.click(await screen.findByTestId('game-shortcut-add-all'));
    await waitFor(() =>
      expect(toast.success).toHaveBeenCalledWith('Every game is already on your home screen'),
    );
  });

  it('shows nothing on the web or with an empty shelf', async () => {
    renderIt();
    expect(screen.queryByTestId('game-shortcut-add-all')).not.toBeInTheDocument();
    stubPlugin(undefined);
    renderIt([]);
    expect(screen.queryByTestId('game-shortcut-add-all')).not.toBeInTheDocument();
  });
});
