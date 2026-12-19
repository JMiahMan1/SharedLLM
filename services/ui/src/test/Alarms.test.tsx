import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import Alarms from '../pages/Alarms';
import { NAV_PAGES } from '../components/layout/navItems';
import { startLoopingAlarm } from '../lib/chime';
import { renderWithProviders } from './render';
import { server } from './setup';

// The page and the shared ring store both pull lib/chime; mock it whole so no
// real audio, interval or Capacitor plugin is touched in tests.
vi.mock('../lib/chime', () => ({
  unlockChime: vi.fn(),
  playChime: vi.fn(),
  playTimerSound: vi.fn(),
  startLoopingAlarm: vi.fn(),
  stopLoopingAlarm: vi.fn(),
  EMOJI_PRESETS: [{ emoji: '🥚', label: 'Egg Timer' }],
  ALARM_SOUNDS: [{ id: 'classic', label: 'Classic' }],
}));

const signInAs = (username: string, isAdmin: boolean, familyRole?: string) => {
  localStorage.setItem('jarvis_api_key', 'test-key');
  localStorage.setItem(
    'jarvis_user',
    JSON.stringify({ username, is_admin: isAdmin, ...(familyRole ? { family_role: familyRole } : {}) }),
  );
};

beforeEach(() => {
  localStorage.clear();
  vi.mocked(startLoopingAlarm).mockClear();
});

const openForm = async () => {
  fireEvent.click(await screen.findByTestId('alarms-new-button'));
  fireEvent.change(await screen.findByLabelText('Title'), { target: { value: 'Family Dinner' } });
  fireEvent.change(screen.getByLabelText('Time or duration'), { target: { value: '6:00pm' } });
};

describe('Alarms page', () => {
  it('is reachable from the navigation as a first-class page', () => {
    const entry = NAV_PAGES.find((p) => p.path === '/alarms');
    expect(entry).toBeDefined();
    expect(entry?.label).toBe('Alarms');
    expect(entry?.group).toBe('everyday');
  });

  it('lists alarms and separates personal from household ones', async () => {
    renderWithProviders(<Alarms />, { route: '/alarms' });

    expect(await screen.findByTestId('alarms-page')).toBeInTheDocument();
    expect(await screen.findByText('Kitchen Timer')).toBeInTheDocument();

    // The default fixture is a personal timer: it lives under Mine, not Household.
    fireEvent.click(screen.getByTestId('alarms-filter-household'));
    expect(await screen.findByTestId('alarms-empty')).toBeInTheDocument();
    expect(screen.queryByText('Kitchen Timer')).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('alarms-filter-mine'));
    expect(await screen.findByText('Kitchen Timer')).toBeInTheDocument();
  });

  it('creates a household alarm with multiple target devices', async () => {
    signInAs('default', true);
    const requests: Record<string, unknown>[] = [];
    server.use(
      http.post('/api/communication/timers', async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        requests.push(body);
        return HttpResponse.json({ status: 'SUCCESS', message: `Set ${String(body.title)}.` });
      }),
    );

    renderWithProviders(<Alarms />, { route: '/alarms' });
    await openForm();

    fireEvent.click(screen.getByTestId('alarms-scope-household'));
    fireEvent.click(screen.getByRole('button', { name: /mobile app \(phone alarm\)/i }));
    fireEvent.click(screen.getByRole('button', { name: /kitchen display \(esphome\)/i }));
    // The form says which devices are selected and that the phone rings.
    expect(screen.getByTestId('alarms-target-summary').textContent).toMatch(/Mobile App/);
    expect(screen.getByTestId('alarms-target-summary').textContent).toMatch(/Kitchen Display/);

    fireEvent.click(screen.getByTestId('alarms-save'));

    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]).toMatchObject({
      title: 'Family Dinner',
      type: 'alarm',
      duration_str: '6:00pm',
      scope: 'household',
      target_device: 'phone',
      target_devices: ['esphome:kitchen_display'],
    });
  });

  it('keeps the household scope out of reach for non-admins, with a clear reason', async () => {
    signInAs('kid', false, 'child');
    server.use(
      http.get('/api/users/me', () => HttpResponse.json({ username: 'kid', is_admin: false, family_role: 'child' })),
    );

    renderWithProviders(<Alarms />, { route: '/alarms' });
    await openForm();

    const household = screen.getByTestId('alarms-scope-household');
    expect(household).toBeDisabled();
    expect(screen.getByText(/only an admin can set household alarms/i)).toBeInTheDocument();
  });

  it('lets a parent target a child\u2019s phone and shows who it is for', async () => {
    signInAs('parent', true);
    const requests: Record<string, unknown>[] = [];
    server.use(
      http.get('/api/communication/timers/devices', () => HttpResponse.json({
        devices: [
          { id: 'phone', name: 'Mobile App (Phone Alarm)', kind: 'phone', has_speaker: true, has_screen: true },
          {
            id: 'phone:kid',
            name: "Kid's Phone (Mobile App)",
            kind: 'phone',
            member: 'kid',
            member_name: 'Kid',
            member_role: 'child',
            is_minor: true,
            has_speaker: true,
            has_screen: true,
          },
        ],
      })),
      http.post('/api/communication/timers', async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        requests.push(body);
        return HttpResponse.json({ status: 'SUCCESS', message: `Set ${String(body.title)}.` });
      }),
    );

    renderWithProviders(<Alarms />, { route: '/alarms' });
    await openForm();

    // The For selector lists the member phones the backend offered this parent.
    const forSelect = screen.getByTestId('alarms-for-select');
    fireEvent.change(forSelect, { target: { value: 'kid' } });
    expect(screen.getByTestId('alarms-target-summary').textContent).toMatch(/Kid's Phone/);

    fireEvent.click(screen.getByTestId('alarms-save'));
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]).toMatchObject({
      title: 'Family Dinner',
      type: 'alarm',
      target_user: 'kid',
      target_device: 'phone:kid',
    });
  });

  it('hides the For selector from children', async () => {
    signInAs('kid', false, 'child');
    server.use(
      http.get('/api/users/me', () => HttpResponse.json({ username: 'kid', is_admin: false, family_role: 'child' })),
      http.get('/api/communication/timers/devices', () => HttpResponse.json({
        devices: [
          { id: 'phone', name: 'Mobile App (Phone Alarm)', kind: 'phone', has_speaker: true, has_screen: true },
          {
            id: 'phone:kid',
            name: "Kid's Phone (Mobile App)",
            kind: 'phone',
            member: 'kid',
            member_name: 'Kid',
            is_minor: true,
            has_speaker: true,
            has_screen: true,
          },
        ],
      })),
    );

    renderWithProviders(<Alarms />, { route: '/alarms' });
    await openForm();

    expect(screen.queryByTestId('alarms-for-select')).not.toBeInTheDocument();
  });

  it('rings an expired alarm once, and Stop on the page silences it', async () => {
    server.use(
      http.get('/api/communication/timers', () => HttpResponse.json([
        {
          id: 'ring-1',
          type: 'alarm',
          title: 'Wake up',
          expires_at: '2020-01-01T07:00:00',
          active: true,
          scope: 'user',
          emoji: '⏰',
        },
      ])),
    );

    renderWithProviders(<Alarms />, { route: '/alarms' });

    const banner = await screen.findByTestId('alarms-ringing-banner');
    expect(within(banner).getByText(/Wake up/)).toBeInTheDocument();
    expect(within(banner).getByTestId('alarms-snooze-5')).toBeInTheDocument();
    expect(within(banner).getByTestId('alarms-plus-1')).toBeInTheDocument();

    // The countdown ticks re-run the expiry effect; the ring starts only once.
    await waitFor(() => expect(startLoopingAlarm).toHaveBeenCalledTimes(1));

    fireEvent.click(within(banner).getByRole('button', { name: /stop wake up/i }));
    await waitFor(() => expect(screen.queryByTestId('alarms-ringing-banner')).not.toBeInTheDocument());
  });
});
