import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import TimeLimitsCard from './TimeLimitsCard';
import { metricRows } from './timeMetrics';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';
import type { GuardianInsights, GuardianMetricDay } from '../../types/api';

const now = new Date();

function day(index: number, over: Partial<GuardianMetricDay> = {}): GuardianMetricDay {
  const d = new Date(now.getTime() - (13 - index) * 24 * 60 * 60 * 1000);
  return {
    day: d.toISOString().slice(0, 10),
    limit_min: 180, used_min: index < 9 ? 200 : 90, over_min: index < 9 ? 20 : 0,
    under_min: index < 9 ? 0 : 90, extra_min: index < 7 ? 30 : 0, extra_used_min: index < 7 ? 20 : 0,
    extra_count: index < 7 ? 1 : 0, requests_made: 1, requests_granted: index < 7 ? 1 : 0,
    requests_declined: index === 7 ? 1 : 0, requests_expired: 0, requests_pending: 0,
    avg_decision_s: 600, locks: 1, locked_minutes: 60, app_blocks: 0,
    locks_by_reason: { limit: 1 }, reason_minutes: { limit: 60 }, unlocks_by_kind: index < 7 ? { bonus: 1 } : {},
    unlocks_by_parent: index < 7 ? { Dad: 1 } : {}, app_limit_hits: {}, top_apps: [],
    first_use: null, last_use: null, bedtime_attempts: 0, usage_reported: true,
    device_seen: true, data_issue: false, extra_grants: [], ...over,
  };
}

function insights(over: Partial<GuardianInsights> = {}): GuardianInsights {
  return {
    username: 'kid', days: 14,
    daily: Array.from({ length: 14 }, (_, i) => day(i)),
    summary: {
      days: 14, avg_used_min: 161, avg_extra_min: 15, extra_min: 210, extra_used_min: 140,
      requests_made: 14, requests_granted: 7, requests_declined: 7, requests_expired: 0,
      requests_pending: 0, approval_rate: 0.5, avg_decision_s: 600, locks: 14,
      locked_minutes: 840, locks_by_reason: { limit: 14 }, reason_minutes: { limit: 840 }, unlocks_by_kind: { bonus: 7 },
      unlocks_by_parent: { Dad: 7 }, app_limit_hits: {}, data_issues: [],
    },
    insights: [{
      id: 'limit_fit', tone: 'amber', title: 'Consider raising Kid\'s daily limit',
      detail: 'Kid hit their limit 9 of the last 14 days and got extra time on 7 of them — consider 3h 45m.',
      action: { type: 'limit', minutes: 225 },
      numbers: { hit_days: 9, days: 14 },
    }, {
      id: 'data_health', tone: 'rose', title: 'Usage is not arriving',
      detail: 'No screen time arrived while the tablet was still checking in.',
      numbers: {},
    }],
    rules: { daily_limit_min: 180 },
    ...over,
  };
}

beforeEach(() => {
  server.use(http.get('*/api/guardian/insights/kid', () => HttpResponse.json(insights())));
});

describe('TimeLimitsCard', () => {
  it('shows used, extra and the limit, with approval-rate chips', async () => {
    renderWithProviders(<TimeLimitsCard username="kid" name="Kid" />);
    expect(await screen.findByTestId('time-metrics-card')).toHaveTextContent('Time & limits');
    expect(await screen.findByTestId('time-metrics-chips')).toHaveTextContent('50% of asks approved');
    expect(screen.getByTestId('time-metrics-chips')).toHaveTextContent('Extra 15m a day (3h 30m over 14 days)');
    expect(screen.getByRole('img', { name: /extra time granted and the daily limit/ })).toBeInTheDocument();
    const rows = metricRows(insights().daily);
    expect(rows[0]).toMatchObject({ used: 200, extra: 30, limit: 180 });
  });

  it('offers a suggestion that only prefills the editor', async () => {
    const apply = vi.fn();
    renderWithProviders(<TimeLimitsCard username="kid" name="Kid" onApplyLimit={apply} />);
    const button = await screen.findByTestId('apply-limit_fit');
    expect(button).toHaveTextContent('Use 3h 45m');
    fireEvent.click(button);
    expect(apply).toHaveBeenCalledWith(225);
    expect(screen.getByTestId('insight-data_health')).toHaveTextContent('Usage is not arriving');
  });

  it('says so when there is nothing to suggest', async () => {
    server.use(http.get('*/api/guardian/insights/kid', () => HttpResponse.json(insights({ insights: [] }))));
    renderWithProviders(<TimeLimitsCard username="kid" name="Kid" />);
    expect(await screen.findByTestId('time-insights-empty')).toHaveTextContent('The settings look like a good fit');
  });
});
