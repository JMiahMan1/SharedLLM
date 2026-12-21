import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import type { ReactElement } from 'react';
import Guardian from './Guardian';
import { api } from '../services/api';
import { localDay } from '../lib/healthHub';
import type { EntityProtection, GuardianConcern, GuardianRecap, ScreenTimeStatus } from '../types/api';

const auth = vi.hoisted(() => ({
  user: { username: 'dad', is_minor: false } as {
    username: string;
    is_minor: boolean;
    is_admin?: boolean;
    family_role?: string;
  },
}));
vi.mock('../context/AuthContext', () => ({ useAuth: () => auth }));

vi.mock('../services/api', async (importOriginal) => {
  const actual = await importOriginal() as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getFamily: vi.fn(),
      getScreenTimeStatus: vi.fn(),
      getUsage: vi.fn(),
      getGuardianRecap: vi.fn(),
      getGuardianGuidance: vi.fn(),
      getGuardianConcerns: vi.fn(),
      reviewGuardianConcern: vi.fn(),
      downloadGuardianConcernImage: vi.fn(),
      clearGuardianConcern: vi.fn(),
      clearGuardianConcerns: vi.fn(),
      setNotifyLevel: vi.fn(),
      getGuardianJournal: vi.fn(),
      addGuardianJournal: vi.fn(),
      getGuardRequests: vi.fn(),
      getUnlockRequests: vi.fn(async () => ({ requests: [] })),
      decideGuardRequest: vi.fn(),
      getScreenTimeRequests: vi.fn(),
      decideScreenTimeRequest: vi.fn(),
      setScreenRules: vi.fn(),
      getMemberDevices: vi.fn(),
      getMyParents: vi.fn(),
      askToTalk: vi.fn(),
      getEntityProtections: vi.fn(async () => []),
    },
  };
});

const recap: GuardianRecap = {
  week: { start: '2026-10-19', end: '2026-10-25' }, has_data: true,
  screen: { total_min: 600, daily_avg_min: 150, days_reported: 4, prev_total_min: 400, change_pct: 50, busiest_day: '2026-10-20', busiest_min: 200, late_nights: 3 },
  top_apps: [{ package: 'com.google.android.youtube', minutes: 300 }],
  media: [],
  web: { top: [], blocked: [] },
  comms: { calls: 2, call_contacts: 1, messages: 10, message_contacts: 3 },
  faith: { bible_days: 2 },
  concerns: [],
  highlights: [],
};

const status = (technical: boolean): ScreenTimeStatus => ({
  username: 'sam', day: localDay(), rules: { daily_limit_min: 120 }, can_manage: true, technical,
  limit_min: 120, used_min: 75, bonus_min: 0, remaining_min: 45, bedtime_active: false, school_active: false,
  paused: false, locked: false, reason: null, until: null, resets_at: 'x',
  next_lock_at: null, next_lock_reason: null,
});

function Where() {
  const location = useLocation();
  return <span data-testid="where">{location.pathname}{location.search}</span>;
}

const wrap = (ui: ReactElement, path = '/guardian') =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/guardian" element={<>{ui}<Where /></>} />
          <Route path="/family/member/:username?" element={<Where />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );

describe('The family guardian page (a parent)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.user = { username: 'dad', is_minor: false };
    vi.mocked(api.getFamily).mockResolvedValue([
      { username: 'dad', display_name: 'Dad', is_minor: false } as never,
      { username: 'emma', display_name: 'Emma', is_minor: true, family_role: 'teen' } as never,
      { username: 'sam', display_name: 'Sam', is_minor: true, family_role: 'child' } as never,
    ]);
    vi.mocked(api.getScreenTimeStatus).mockResolvedValue(status(true));
    vi.mocked(api.getGuardianRecap).mockResolvedValue({ recap });
    vi.mocked(api.getGuardianGuidance).mockResolvedValue({
      week: recap.week,
      prompts: [{ signal: 'bullying', title: 'Unkind words', ref: 'Psalm 139:14', verse: 'I will praise thee', prayer: 'Pray for Sam.', starter: 'Has anyone said anything to you lately that hurt?' }],
    });
    vi.mocked(api.getGuardianConcerns).mockResolvedValue({
      concerns: [{ category: 'bullying', label: 'Bullying', level: 'high', excerpt: 'nobody likes you', feature: 'sms', at: new Date().toISOString() }],
    });
    vi.mocked(api.getGuardianJournal).mockResolvedValue({ notes: [] });
    vi.mocked(api.addGuardianJournal).mockResolvedValue({} as never);
    vi.mocked(api.getGuardRequests).mockResolvedValue({ requests: [] });
    vi.mocked(api.getScreenTimeRequests).mockResolvedValue({ requests: [] });
    vi.mocked(api.decideGuardRequest).mockResolvedValue({} as never);
    vi.mocked(api.decideScreenTimeRequest).mockResolvedValue({} as never);
    vi.mocked(api.setScreenRules).mockResolvedValue({ rules: {} });
    vi.mocked(api.getMemberDevices).mockResolvedValue({ username: 'emma', devices: [], tamper: [], offline_code: {} });
  });

  it('gathers the guarding cards for the first child', async () => {
    wrap(<Guardian />);
    expect(await screen.findByTestId('guardian-page')).toBeInTheDocument();
    expect(await screen.findByTestId('guardian-screen')).toHaveTextContent('2 h 30 min');
    expect(await screen.findByTestId('guidance-bullying')).toHaveTextContent('Psalm 139:14');
    expect(await screen.findByTestId('guardian-journal')).toBeInTheDocument();
    expect(await screen.findByTestId('member-concerns')).toHaveTextContent('Bullying');
    expect(await screen.findByTestId('open-requests')).toBeInTheDocument();
    expect(await screen.findByTestId('screen-time-controls')).toBeInTheDocument();
    expect(await screen.findByTestId('member-devices')).toBeInTheDocument();
    expect(screen.getByTestId('guardian-full-page')).toHaveAttribute('href', '/family/member/emma');
  });

  it('switches between children', async () => {
    wrap(<Guardian />);
    fireEvent.click(await screen.findByRole('button', { name: 'Sam' }));
    await waitFor(() => expect(screen.getByTestId('guardian-full-page')).toHaveAttribute('href', '/family/member/sam'));
    expect(await screen.findByTestId('guardian-screen')).toBeInTheDocument();
  });

  it('filters guardian sections by domain and shows child status bar', async () => {
    wrap(<Guardian />);
    expect(await screen.findByTestId('guardian-child-status')).toHaveTextContent('45 min remaining today');
    expect(screen.getByTestId('guardian-domain-nav')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Heart & Faith' }));
    expect(screen.getByRole('tab', { name: 'Heart & Faith' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('guidance-bullying')).toBeInTheDocument();
    expect(screen.queryByTestId('screen-time-controls')).toBeNull();

    fireEvent.click(screen.getByRole('tab', { name: 'All areas' }));
    expect(await screen.findByTestId('screen-time-controls')).toBeInTheDocument();
  });

  it('keeps the old /guardian?child= links working', async () => {
    wrap(<Guardian />, '/guardian?child=sam');
    expect(await screen.findByTestId('where')).toHaveTextContent('/family/member/sam');
  });

  it('lets an admin confirm a concern and keeps the controls from non-parents', async () => {
    const concern: GuardianConcern = {
      id: 'c1',
      category: 'bullying',
      label: 'Bullying',
      level: 'high',
      excerpt: 'nobody likes you',
      context: 'a wider piece of context around the words',
      item: 'Unknown',
      feature: 'sms',
      at: new Date().toISOString(),
    };
    auth.user = { username: 'dad', is_minor: false, is_admin: true };
    vi.mocked(api.getGuardianConcerns).mockResolvedValue({ concerns: [concern] });
    vi.mocked(api.reviewGuardianConcern).mockResolvedValue({ concern } as never);
    const view = wrap(<Guardian />);

    fireEvent.click(await screen.findByRole('button', { name: /confirm/i }));
    await waitFor(() =>
      expect(api.reviewGuardianConcern).toHaveBeenCalledWith('emma', 'c1', 'confirmed', ''),
    );
    expect(screen.getByTestId('concern-review')).toBeInTheDocument();
    view.unmount();

    auth.user = { username: 'mom', is_minor: false };
    vi.mocked(api.getGuardianConcerns).mockResolvedValue({ concerns: [concern] });
    wrap(<Guardian />);
    await waitFor(() => expect(screen.getByTestId('member-concerns')).toHaveTextContent('Bullying'));
    expect(screen.queryByTestId('concern-review')).not.toBeInTheDocument();
  });

  it('says why an image could not be downloaded, in the server\'s words', async () => {
    const concern: GuardianConcern = {
      id: 'c2',
      category: 'violence',
      label: 'Violence',
      level: 'high',
      excerpt: 'flagged picture',
      item: 'photo.png',
      feature: 'photos',
      has_image: true,
      at: new Date().toISOString(),
    };
    auth.user = { username: 'dad', is_minor: false, is_admin: true };
    vi.mocked(api.getGuardianConcerns).mockResolvedValue({ concerns: [concern] });
    const body = new Blob([JSON.stringify({ detail: 'image expired or unavailable' })], { type: 'application/json' });
    vi.mocked(api.downloadGuardianConcernImage).mockRejectedValue({ response: { status: 404, data: body } });
    wrap(<Guardian />);

    fireEvent.click(await screen.findByRole('button', { name: /download image/i }));
    expect(await screen.findByText('image expired or unavailable')).toBeInTheDocument();
  });

  it('clears one concern only after the parent confirms', async () => {
    const concern: GuardianConcern = {
      id: 'c3', category: 'violence', label: 'Violence', level: 'high', excerpt: 'flagged picture',
      feature: 'media', at: new Date().toISOString(),
    };
    auth.user = { username: 'dad', is_minor: false, is_admin: true };
    vi.mocked(api.getGuardianConcerns).mockResolvedValue({ concerns: [concern] });
    vi.mocked(api.clearGuardianConcern).mockResolvedValue({ cleared: ['c3'] });
    wrap(<Guardian />);

    fireEvent.click(await screen.findByTestId('concern-clear'));
    expect(api.clearGuardianConcern).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('concern-clear-confirm'));
    await waitFor(() => expect(api.clearGuardianConcern).toHaveBeenCalledWith(expect.any(String), 'c3'));
  });

  it('clears every concern from Clear all, after confirming', async () => {
    const concern: GuardianConcern = {
      id: 'c4', category: 'violence', label: 'Violence', level: 'high', excerpt: 'x',
      feature: 'media', at: new Date().toISOString(),
    };
    auth.user = { username: 'dad', is_minor: false, is_admin: true };
    vi.mocked(api.getGuardianConcerns).mockResolvedValue({ concerns: [concern] });
    vi.mocked(api.clearGuardianConcerns).mockResolvedValue({ cleared: ['c4'] });
    wrap(<Guardian />);

    fireEvent.click(await screen.findByRole('button', { name: /^clear all$/i }));
    fireEvent.click(screen.getByRole('button', { name: /yes, clear all/i }));
    await waitFor(() => expect(api.clearGuardianConcerns).toHaveBeenCalledTimes(1));
  });

  it('lets each parent choose how serious a concern must be to notify them, for this child', async () => {
    auth.user = { username: 'dad', is_minor: false, family_role: 'father' };
    const base = status(false);
    vi.mocked(api.getScreenTimeStatus).mockResolvedValue({
      ...base, rules: { ...base.rules, monitoring: 'high', notify_levels: { mom: 'all' } },
    });
    vi.mocked(api.getGuardianConcerns).mockResolvedValue({ concerns: [] });
    vi.mocked(api.setNotifyLevel).mockResolvedValue({ level: 'severe', effective: 'severe' });
    wrap(<Guardian />);

    const group = await screen.findByTestId('concern-notify-level');
    // Dad has not chosen: he follows the child's default, not mom's choice.
    expect(await within(group).findByRole('radio', { name: 'High & severe' })).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('member-concerns-empty')).toBeInTheDocument();
    fireEvent.click(within(group).getByRole('radio', { name: 'Severe only' }));
    await waitFor(() => expect(api.setNotifyLevel).toHaveBeenCalledWith('emma', 'severe'));
  });

  it('shows no notification choice to an admin who is not a parent', async () => {
    auth.user = { username: 'dad', is_minor: false, is_admin: true };
    vi.mocked(api.getGuardianConcerns).mockResolvedValue({ concerns: [] });
    wrap(<Guardian />);
    expect(await screen.findByTestId('member-concerns')).toBeInTheDocument();
    expect(screen.queryByTestId('concern-notify-level')).not.toBeInTheDocument();
  });

  it('steps back to the recap that was sent, and opens the week a notice names', async () => {
    vi.mocked(api.getGuardianRecap).mockImplementation(async (_user, day) => (day
      ? { recap: { ...recap, week: { start: '2026-10-12', end: '2026-10-18' } }, current: false, saved: true, weeks: ['2026-10-19', '2026-10-12'] }
      : { recap, current: true, saved: false, weeks: ['2026-10-19', '2026-10-12'] }));
    wrap(<Guardian />);
    expect(await screen.findByTestId('guardian-recap-range')).toHaveTextContent('(so far)');
    expect(screen.getByRole('button', { name: 'Next week' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Previous week' }));
    await waitFor(() => expect(api.getGuardianRecap).toHaveBeenCalledWith(expect.any(String), '2026-10-12'));
    await waitFor(() => expect(screen.getByTestId('guardian-recap-range')).not.toHaveTextContent('(so far)'));
  });

  it('explains itself to someone who is not a parent', async () => {
    vi.mocked(api.getFamily).mockRejectedValue(Object.assign(new Error('no'), { isAxiosError: true, response: { status: 403 } }));
    wrap(<Guardian />);
    expect(await screen.findByTestId('guardian-not-a-parent')).toBeInTheDocument();
  });

  it('says plainly when there are no children yet', async () => {
    vi.mocked(api.getFamily).mockResolvedValue([{ username: 'dad', display_name: 'Dad', is_minor: false } as never]);
    wrap(<Guardian />);
    expect(await screen.findByTestId('guardian-no-children')).toBeInTheDocument();
  });

  it('shows active entity locks with entity, holder, area and status', async () => {
    vi.mocked(api.getEntityProtections).mockResolvedValue([
      {
        entity_id: 'climate.hallway',
        permitted_usernames: ['emma'],
        granted_by: 'dad',
        granted_at: '2026-01-01T00:00:00+00:00',
        note: 'guest tablet',
        area_id: 'area.kitchen',
      },
      {
        entity_id: 'lock.front_door',
        permitted_usernames: [],
        granted_by: 'dad',
        granted_at: '2026-01-01T00:00:00+00:00',
        note: null,
      },
    ]);
    wrap(<Guardian />);
    await screen.findByTestId('guardian-domain-nav');
    fireEvent.click(screen.getByRole('tab', { name: 'Safety & Devices' }));
    expect(await screen.findByText('climate.hallway')).toBeInTheDocument();
    expect(await screen.findByText(/@emma/)).toBeInTheDocument();
    expect(await screen.findByText('area.kitchen')).toBeInTheDocument();
    // Both rows carry the Locked badge.
    expect(screen.getAllByText('Locked')).toHaveLength(2);
    // No permit: admins and the default user only.
    expect(screen.getByText(/Admins and the default user only/)).toBeInTheDocument();
  });

  it('says nothing is locked when there are no entity locks', async () => {
    // Its own answer, not the previous test's: clearAllMocks keeps implementations.
    vi.mocked(api.getEntityProtections).mockResolvedValue([]);
    wrap(<Guardian />);
    await screen.findByTestId('guardian-domain-nav');
    fireEvent.click(screen.getByRole('tab', { name: 'Safety & Devices' }));
    expect(await screen.findByText('No active entity locks.')).toBeInTheDocument();
  });

  it('shows an error state with a retry when the locks cannot be loaded', async () => {
    // A 503 whose JSON body carries identity's own words, as axios delivers it.
    vi.mocked(api.getEntityProtections).mockRejectedValue(
      Object.assign(new Error('bad'), { isAxiosError: true, response: { status: 503, data: { detail: 'identity is down right now' } } }),
    );
    wrap(<Guardian />);
    await screen.findByTestId('guardian-domain-nav');
    fireEvent.click(screen.getByRole('tab', { name: 'Safety & Devices' }));
    expect(await screen.findByText(/identity is down right now/)).toBeInTheDocument();
    const retry = await screen.findByRole('button', { name: /try again/i });
    expect(retry.className).toMatch(/pointer-coarse:min-h-11/);
    fireEvent.click(retry);
    expect(api.getEntityProtections).toHaveBeenCalledTimes(2);
  });

  it('shows skeletons while the entity locks load', async () => {
    let resolveLocks!: (value: EntityProtection[]) => void;
    const pending = new Promise<EntityProtection[]>((res) => {
      resolveLocks = res;
    });
    vi.mocked(api.getEntityProtections).mockReturnValue(pending);
    wrap(<Guardian />);
    await screen.findByTestId('guardian-domain-nav');
    fireEvent.click(screen.getByRole('tab', { name: 'Safety & Devices' }));
    expect(await screen.findByTestId('guardian-entity-locks')).toBeInTheDocument();
    resolveLocks([
      { entity_id: 'climate.hallway', permitted_usernames: ['emma'], granted_by: 'dad', granted_at: '2026-01-01T00:00:00+00:00' },
    ]);
    await waitFor(() => expect(screen.getByText('climate.hallway')).toBeInTheDocument());
  });
});

describe('The family guardian page (a child)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.user = { username: 'emma', is_minor: true };
    vi.mocked(api.getMyParents).mockResolvedValue({ parents: ['dad', 'mom'] });
    vi.mocked(api.askToTalk).mockResolvedValue({ told: ['mom'] });
    vi.mocked(api.getScreenTimeStatus).mockResolvedValue({ ...status(false), can_manage: false });
    vi.mocked(api.getGuardRequests).mockResolvedValue({ requests: [] });
    vi.mocked(api.getScreenTimeRequests).mockResolvedValue({ requests: [] });
  });

  it('shows their own guarding tools, not the family list', async () => {
    wrap(<Guardian />);
    expect(await screen.findByTestId('guardian-page')).toBeInTheDocument();
    expect(await screen.findByTestId('talk-request')).toBeInTheDocument();
    expect(screen.queryByTestId('guardian-screen')).toBeNull();
    expect(api.getFamily).not.toHaveBeenCalled();
  });
});
