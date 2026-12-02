import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { WakeVoiceSettingState } from '../../lib/wakeVoice';

const auth = vi.hoisted(() => ({ user: { username: 'casey', display_name: 'Casey', is_admin: false, family_role: 'adult_child' } }));
vi.mock('../../context/AuthContext', () => ({ useAuth: () => ({ user: auth.user }) }));
const api = vi.hoisted(() => ({
  getWakeVoiceSetting: vi.fn(),
  setWakeVoiceSetting: vi.fn(),
  deleteWakeVoicePerson: vi.fn(),
  getFamily: vi.fn(),
}));
vi.mock('../../services/api', () => ({ api }));
vi.mock('react-hot-toast', () => ({ default: { success: vi.fn(), error: vi.fn() } }));

import WakeVoiceClipsPanel from './WakeVoiceClipsPanel';

const adult: WakeVoiceSettingState = {
  username: 'casey', enabled: false, managed_by_parent: false, can_change: true,
  retention_days: 30, max_clips_per_person: 500,
};
const child: WakeVoiceSettingState = {
  username: 'robin', enabled: false, managed_by_parent: true, can_change: false,
  retention_days: 30, max_clips_per_person: 500,
};

const draw = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <WakeVoiceClipsPanel />
    </QueryClientProvider>,
  );

describe('WakeVoiceClipsPanel', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    auth.user = { username: 'casey', display_name: 'Casey', is_admin: false, family_role: 'adult_child' };
    api.getWakeVoiceSetting.mockResolvedValue(adult);
    api.getFamily.mockResolvedValue([]);
    api.deleteWakeVoicePerson.mockResolvedValue(4);
  });

  it('is off by default and says the retention', async () => {
    draw();
    const toggle = await screen.findByTestId('wake-voice-setting-toggle');
    await waitFor(() => expect(toggle).toBeEnabled());
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByTestId('wake-voice-clips-panel')).toHaveTextContent('30 days');
    expect(screen.getByTestId('wake-voice-clips-panel')).toHaveTextContent('at most 500 per person');
  });

  it('a grown member turns it on for themselves', async () => {
    api.setWakeVoiceSetting.mockResolvedValue({ ...adult, enabled: true });
    draw();
    await userEvent.click(await screen.findByTestId('wake-voice-setting-toggle'));
    expect(api.setWakeVoiceSetting).toHaveBeenCalledWith(true, 'me');
    await waitFor(() => expect(screen.getByTestId('wake-voice-setting-toggle')).toHaveAttribute('aria-checked', 'true'));
  });

  it('a child sees it read-only and a parent manages it', async () => {
    auth.user = { username: 'robin', display_name: 'Robin', is_admin: false, family_role: 'child' };
    api.getWakeVoiceSetting.mockResolvedValue(child);
    draw();
    const toggle = await screen.findByTestId('wake-voice-setting-toggle');
    await waitFor(() => expect(toggle).toBeDisabled());
    expect(screen.getByTestId('wake-voice-managed')).toHaveTextContent('A parent manages this');
    expect(screen.queryByTestId('wake-voice-setting-person')).not.toBeInTheDocument();
    await userEvent.click(toggle);
    expect(api.setWakeVoiceSetting).not.toHaveBeenCalled();
  });

  it('a parent picks a child and switches it for them', async () => {
    auth.user = { username: 'mom', display_name: 'Mom', is_admin: false, family_role: 'mother' };
    api.getFamily.mockResolvedValue([
      { username: 'mom', display_name: 'Mom', family_role: 'mother', is_minor: false, is_admin: false },
      { username: 'robin', display_name: 'Robin', family_role: 'child', is_minor: true, is_admin: false },
    ]);
    api.getWakeVoiceSetting.mockImplementation(async (who: string) => (
      who === 'robin' ? { ...child, can_change: true } : { ...adult, username: 'mom' }
    ));
    api.setWakeVoiceSetting.mockResolvedValue({ ...child, enabled: true, can_change: true });
    draw();
    const select = await screen.findByTestId('wake-voice-setting-person');
    await screen.findByRole('option', { name: /Robin/ });
    await userEvent.selectOptions(select, 'robin');
    await waitFor(() => expect(screen.getByTestId('wake-voice-setting-toggle')).toBeEnabled());
    await userEvent.click(screen.getByTestId('wake-voice-setting-toggle'));
    expect(api.setWakeVoiceSetting).toHaveBeenCalledWith(true, 'robin');
  });

  it('deletes every clip for the person on screen', async () => {
    const original = window.confirm;
    window.confirm = vi.fn(() => true);
    draw();
    await screen.findByTestId('wake-voice-delete-all');
    await userEvent.click(screen.getByTestId('wake-voice-delete-all'));
    expect(api.deleteWakeVoicePerson).toHaveBeenCalledWith('casey');
    window.confirm = original;
  });
});
