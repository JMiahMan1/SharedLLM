import { describe, expect, it } from 'vitest';
import { screen, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import AdminGuardianOverview from './AdminGuardianOverview';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';

describe('AdminGuardianOverview', () => {
  it('puts every child in one table and flags missing usage', async () => {
    server.use(http.get('*/api/admin/guardian/metrics', () => HttpResponse.json({
      days: 30,
      children: [{
        username: 'kid', name: 'Kid', avg_used_min: 150, limit_min: 180, avg_extra_min: 20,
        locks_per_day: 1.2, unlocks_per_week: 3, approval_rate: 0.6, data_issue: true,
        data_issue_days: ['2026-11-28'],
      }, {
        username: 'sib', name: 'Sib', avg_used_min: 60, limit_min: null, avg_extra_min: 0,
        locks_per_day: 0, unlocks_per_week: 0, approval_rate: null, data_issue: false,
        data_issue_days: [],
      }],
    })));
    renderWithProviders(<AdminGuardianOverview />);
    const table = await screen.findByTestId('admin-guardian-overview');
    const kid = await screen.findByTestId('admin-guardian-kid');
    expect(within(table).getByText('Kid')).toBeInTheDocument();
    expect(within(table).getByText('2h 30m')).toBeInTheDocument();
    expect(within(kid).getByText('missing')).toHaveAttribute('title', '2026-11-28');
    expect(within(screen.getByTestId('admin-guardian-sib')).getByText('ok')).toBeInTheDocument();
  });
});
