import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createRef } from 'react';
import GamePlayer from './GamePlayer';

vi.mock('../../hooks/useHaptics', () => ({
  useHaptics: () => ({ trigger: vi.fn() }),
}));

vi.mock('./GameArtwork', () => ({
  default: () => <div data-testid="mock-game-artwork" />,
}));

const ORIGIN = 'https://games.example.com';

function renderPlayer(overrides: Partial<Parameters<typeof GamePlayer>[0]> = {}) {
  const onClose = vi.fn();
  const frameRef = createRef<HTMLIFrameElement | null>();
  const props = {
    slug: 'family-jubilee',
    title: 'Jubilee',
    src: `${ORIGIN}/play/family-jubilee?embed=1`,
    frameRef,
    onClose,
    ...overrides,
  };
  const view = render(<GamePlayer {...props} />);
  return { ...view, onClose, frameRef };
}

function relay(data: unknown, origin = ORIGIN) {
  window.dispatchEvent(new MessageEvent('message', { data, origin }));
}

async function markReady() {
  relay({ source: 'arcade-relay', type: 'ready' });
  await waitFor(() =>
    expect(screen.getByTestId('family-player-splash')).toHaveAttribute('aria-hidden', 'true'),
  );
}

describe('GamePlayer', () => {
  beforeEach(() => {
    window.history.replaceState(null, '');
  });

  afterEach(() => {
    window.history.replaceState(null, '');
  });

  it('popstate during Jubilee keeps onClose uncalled, re-pushes history state, and opens the exit confirmation', async () => {
    const { onClose } = renderPlayer();
    await markReady();

    window.history.back();

    await screen.findByTestId('family-player-exit-confirm');
    expect(onClose).not.toHaveBeenCalled();
    expect(window.history.state).toMatchObject({ familyGame: true });
  });

  it('clicking Keep playing closes the confirmation without calling onClose', async () => {
    const { onClose } = renderPlayer();
    await markReady();

    window.history.back();
    await screen.findByTestId('family-player-exit-confirm');

    fireEvent.click(screen.getByTestId('family-player-exit-confirm-keep'));

    await waitFor(() =>
      expect(screen.queryByTestId('family-player-exit-confirm')).not.toBeInTheDocument(),
    );
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByTestId('family-player')).toBeInTheDocument();
  });

  it('clicking the confirmation backdrop keeps the game running', async () => {
    const { onClose } = renderPlayer();
    await markReady();

    window.history.back();
    const dialog = await screen.findByTestId('family-player-exit-confirm');

    fireEvent.click(dialog);

    await waitFor(() =>
      expect(screen.queryByTestId('family-player-exit-confirm')).not.toBeInTheDocument(),
    );
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByTestId('family-player')).toBeInTheDocument();
  });

  it('clicking Exit game calls onClose', async () => {
    const { onClose } = renderPlayer();
    await markReady();

    window.history.back();
    await screen.findByTestId('family-player-exit-confirm');

    fireEvent.click(screen.getByTestId('family-player-exit-confirm-exit'));

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it('pressing Escape during Jubilee opens the confirmation dialog instead of closing immediately, and pressing Escape again dismisses it', async () => {
    const { onClose } = renderPlayer();
    await markReady();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(await screen.findByTestId('family-player-exit-confirm')).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: 'Escape' });
    await waitFor(() =>
      expect(screen.queryByTestId('family-player-exit-confirm')).not.toBeInTheDocument(),
    );
    expect(onClose).not.toHaveBeenCalled();
  });

  it('explicit arcade-relay exit closes directly without showing the prompt', async () => {
    const { onClose } = renderPlayer();
    await markReady();

    relay({ source: 'arcade-relay', type: 'exit' });

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('family-player-exit-confirm')).not.toBeInTheDocument();
  });

  it('non-Jubilee games still close immediately on popstate', async () => {
    const { onClose } = renderPlayer({
      slug: 'family-cloud-hop',
      title: 'Cloud Hop',
      src: `${ORIGIN}/play/family-cloud-hop?embed=1`,
    });
    await markReady();

    window.history.back();

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('family-player-exit-confirm')).not.toBeInTheDocument();
  });

  it('non-Jubilee games still close immediately on Escape', async () => {
    const { onClose } = renderPlayer({
      slug: 'family-cloud-hop',
      title: 'Cloud Hop',
      src: `${ORIGIN}/play/family-cloud-hop?embed=1`,
    });
    await markReady();

    fireEvent.keyDown(window, { key: 'Escape' });

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('family-player-exit-confirm')).not.toBeInTheDocument();
  });
});
