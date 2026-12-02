import { act, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { openVoiceAssistant, takePendingVoiceRequest } from '../../lib/voiceLaunch';

const mocks = vi.hoisted(() => ({
  auth: {
    token: 'token' as string | null,
    isLoading: false,
    user: { id: 7, username: 'alex' },
  },
}));

vi.mock('../../context/AuthContext', () => ({ useAuth: () => mocks.auth }));
vi.mock('./VoiceAssistantOverlay', () => ({
  default: ({ isOpen }: { isOpen: boolean }) => isOpen ? <div data-testid="voice-overlay" /> : null,
}));

import VoiceAssistantHost from './VoiceAssistantHost';

function Where() {
  return <span data-testid="where">{useLocation().pathname}</span>;
}

function mount(path: string) {
  window.history.replaceState(null, '', path);
  return render(
    <MemoryRouter initialEntries={[path]}>
      <VoiceAssistantHost />
      <Where />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  takePendingVoiceRequest();
  mocks.auth.token = 'token';
  mocks.auth.isLoading = false;
});

describe('VoiceAssistantHost', () => {
  it('opens a header request over the current page without navigating home', async () => {
    mount('/family?chat=7');

    await act(async () => openVoiceAssistant());

    expect(screen.getByTestId('voice-overlay')).toBeTruthy();
    expect(screen.getByTestId('where').textContent).toBe('/family');
    expect(window.location.pathname).toBe('/family');
  });

  it('opens a voice deep link over another page and removes only the voice parameter', async () => {
    mount('/family?voice=1&chat=7');

    expect(await screen.findByTestId('voice-overlay')).toBeTruthy();
    expect(screen.getByTestId('where').textContent).toBe('/family');
    expect(window.location.pathname).toBe('/family');
    expect(window.location.search).toBe('?chat=7');
  });

  it('does not render the assistant when signed out', () => {
    mocks.auth.token = null;
    mount('/family?voice=1');

    expect(screen.queryByTestId('voice-overlay')).toBeNull();
    expect(screen.getByTestId('where').textContent).toBe('/family');
  });
});
