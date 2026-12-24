import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import LocksCard from './LocksCard';
import { lockEnding, lockWhen } from './lockHistory';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';
import type { GuardianLocks, GuardianLocksDay, GuardianLockSession } from '../../types/api';

const now = new Date();
const at = (hoursAgo: number) => new Date(now.getTime() - hoursAgo * 60 * 60 * 1000).toISOString();

function session(over: Partial<GuardianLockSession> = {}): GuardianLockSession {
  return {
    id: 'L1', start: at(3), end: at(2), reason: 'bedtime', source: 'server', duration_s: 3600,
    duration_minutes: 60, how: 'time_granted', device_key: 'phone-kid', unlocked_by: 'Dad',
    unlocked_kind: 'bonus', open: false, ...over,
  };
}

function history(over: Partial<GuardianLocks> = {}): GuardianLocks {
  const days: GuardianLocksDay[] = Array.from({ length: 7 }, (_, i) => {
    const d = new Date(now.getTime() - (6 - i) * 24 * 60 * 60 * 1000);
    return {
      day: d.toISOString().slice(0, 10),
      locks: i === 6 ? 1 : 0,
      locked_minutes: i === 6 ? 60 : 0,
      parent_unlocks: i === 6 ? 1 : 0,
      by_reason: (i === 6 ? { bedtime: 1 } : {}) as Record<string, number>,
      by_unlock_kind: (i === 6 ? { bonus: 1 } : {}) as Record<string, number>,
      app_blocks: i === 6 ? 1 : 0,
    };
  });
  return {
    username: 'kid', days: 7, from: at(24 * 7), to: now.toISOString(),
    sessions: [session(), session({ id: 'L2', start: at(28), end: at(26), reason: 'limit', how: 'expired', unlocked_by: null, unlocked_kind: null, duration_minutes: 120 })],
    app_blocks: [{ id: 'B1', package: 'com.google.android.youtube', why: 'limit', start: at(3), end: at(2), duration_minutes: 60, open: false }],
    unlocks: [{ at: at(2.5), parent: 'Dad', kind: 'bonus', minutes: 30 }],
    daily: days,
    summary: {
      locks: 2, locked_minutes: 180, parent_unlocks: 1, average_unlock_minutes: 30,
      by_reason: { bedtime: 1, limit: 1 }, reason_minutes: { bedtime: 60, limit: 120 },
      by_unlock_kind: { bonus: 1 }, by_parent: { Dad: 1 }, top_reason: 'limit',
      blocked_apps: [{ package: 'com.google.android.youtube', blocks: 2, why: 'limit' }],
      top_blocked_app: 'com.google.android.youtube',
    },
    ...over,
  };
}

beforeEach(() => {
  server.use(
    http.get('*/api/guardian/locks/kid', () => HttpResponse.json(history())),
    http.get('*/api/guardian/collector-health/kid', () => HttpResponse.json({
      devices: [{
        device_id: 'phone-kid', device_name: 'Tablet', received_at: now.toISOString(),
        permissions: { usage_access: false },
        problems: [{ kind: 'permission', what: 'usage_access', state: 'denied' }],
      }],
    })),
    http.get('*/api/screen-time/kid/status', () => HttpResponse.json({ username: 'kid', device_kinds: ['tablet'] })),
  );
});

describe('LocksCard', () => {
  it('shows the week in words, what a parent did, and the app blocked most', async () => {
    renderWithProviders(<LocksCard username="kid" name="Kid" />);
    expect(await screen.findByTestId('locks-card')).toHaveTextContent('Locks & unlocks');
    expect(await screen.findByTestId('locks-chips')).toHaveTextContent('Unlocked by a parent 1× this week');
    expect(screen.getByTestId('locks-chips')).toHaveTextContent('Most blocked: YouTube');
    expect(screen.getByTestId('lock-session-L1')).toHaveTextContent('Bedtime');
    expect(screen.getByTestId('lock-session-L1')).toHaveTextContent('ended: Dad gave 30 min');
    expect(screen.getByTestId('lock-session-L2')).toHaveTextContent('ended: expired');
    expect(screen.getByTestId('locks-blocked-apps')).toHaveTextContent('YouTube 2×');
  });

  it('tells a parent when screen time is not being collected', async () => {
    renderWithProviders(<LocksCard username="kid" name="Kid" />);
    const health = await screen.findByTestId('locks-health');
    expect(health).toHaveTextContent("Kid's tablet is missing permission for Usage access (screen time)");
  });

  it('opens every session in a phone-friendly sheet', async () => {
    const base = history();
    const extra = Array.from({ length: 5 }, (_, i) => session({ id: `X${i}`, start: at(10 + i), end: at(9 + i) }));
    server.use(http.get('*/api/guardian/locks/kid', () => HttpResponse.json({ ...base, sessions: [...base.sessions, ...extra] })));
    renderWithProviders(<LocksCard username="kid" name="Kid" />);
    fireEvent.click(await screen.findByTestId('locks-show-all'));
    expect(await screen.findByTestId('locks-sheet')).toHaveTextContent("Kid's locks");
    expect(screen.getByTestId('locks-sheet')).toHaveTextContent('Daily limit');
  });

  it('stops saying still locked once the device reports the unlock', async () => {
    let unlocked = false;
    server.use(http.get('*/api/guardian/locks/kid', () => HttpResponse.json(history({
      sessions: [unlocked
        ? session({ id: 'L3', start: at(0.05), end: now.toISOString(), reason: 'limit' })
        : session({ id: 'L3', start: at(0.05), end: null, reason: 'limit', how: null, unlocked_by: null, unlocked_kind: null, open: true })],
    }))));
    renderWithProviders(<LocksCard username="kid" name="Kid" />);
    expect((await screen.findAllByText(/still locked/)).length).toBeGreaterThan(0);
    unlocked = true;
    await waitFor(() => expect(screen.queryByText(/still locked/)).toBeNull(), { timeout: 8000 });
    expect(screen.getAllByText(/ended: Dad gave/).length).toBeGreaterThan(0);
  }, 12000);

  it('says nothing locked rather than inventing a chart', async () => {
    server.use(http.get('*/api/guardian/locks/kid', () => HttpResponse.json(history({
      sessions: [], app_blocks: [], unlocks: [], daily: history().daily.map((d) => ({ ...d, locks: 0, locked_minutes: 0, parent_unlocks: 0, by_reason: {}, by_unlock_kind: {}, app_blocks: 0 })),
      summary: { ...history().summary, locks: 0, locked_minutes: 0, parent_unlocks: 0, average_unlock_minutes: null, by_reason: {}, reason_minutes: {}, by_unlock_kind: {}, by_parent: {}, top_reason: null, blocked_apps: [], top_blocked_app: null },
    }))));
    renderWithProviders(<LocksCard username="kid" name="Kid" />);
    expect(await screen.findByTestId('locks-card-empty')).toHaveTextContent("Nothing locked Kid's tablet in the last 7 days.");
  });

  it('explains an ending in words a parent uses', () => {
    expect(lockWhen(at(3), at(2))).toMatch(/ to /);
    expect(lockEnding(session(), [])).toBe('ended: Dad gave extra time');
    expect(lockEnding(session({ how: 'parent_unlock' }), [])).toBe('ended: unlocked by Dad');
    expect(lockEnding(session({ how: 'offline_code' }), [])).toBe("ended: unlocked with a parent's offline code");
    expect(lockEnding(session({ end: null, open: true }), [])).toBe('still locked');
  });
});
