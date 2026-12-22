import { describe, expect, it } from 'vitest';
import { screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import HealthOverviewPanel from './HealthOverviewPanel';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';

const overviewFixture = {
  generated_at: '2026-12-21T12:00:00+00:00',
  readiness: {
    status: 'READY',
    services: { gateway: 'OK', identity: 'OK', execution: 'UNREACHABLE', redis: 'OK' },
    inventory: { source: 'control_plane' },
  },
  failed_announcements: [
    {
      announce_id: 'ann1',
      message: 'Dinner is ready',
      user: 'alex',
      room: 'kitchen',
      targets: ['Kitchen'],
      missed: ['Kitchen'],
      attempts: 1,
      next_attempt: '2026-12-21T12:05:00+00:00',
      expires_at: '2026-12-21T13:00:00+00:00',
      digest_sent: false,
      emergency_bypass: true,
    },
  ],
  parked_timers: [
    {
      id: 't1',
      title: 'Burn the toast',
      user_id: 'sam',
      recurrence: null,
      attempts: 5,
      max_attempts: 5,
      last_status: 'failed',
      last_error: 'execution unreachable',
      failed_at: '2026-12-21T10:00:00+00:00',
      expires_at: null,
    },
  ],
  breakers: [
    {
      name: 'execution:announce',
      state: 'open',
      failures: 5,
      fail_max: 5,
      reset_timeout_s: 30,
      retry_after_s: 12.5,
    },
  ],
  audit_events: [
    {
      timestamp: '2026-12-21 11:59:00',
      service: 'identity',
      level: 'INFO',
      message: 'user signed in',
      audit: true,
      context: { event: 'auth.sign_in', user: 'alex', origin: 'web' },
    },
  ],
  errors: {},
};

describe('HealthOverviewPanel', () => {
  it('combines the readiness board, stuck announcements, parked timers, breakers and audit events', async () => {
    server.use(
      http.get('/api/admin/health-overview', () => HttpResponse.json(overviewFixture)),
    );

    renderWithProviders(<HealthOverviewPanel />);

    expect(await screen.findByTestId('health-overview-panel')).toBeInTheDocument();
    expect(screen.getByText('Audit & Health Overview')).toBeInTheDocument();
    // Await the query's first answer; everything below renders with it.
    expect(await screen.findByTestId('overview-status')).toHaveTextContent('READY');

    // Readiness board.
    expect(screen.getByTestId('readiness-board')).toBeInTheDocument();
    expect(screen.getByText('gateway')).toBeInTheDocument();
    expect(screen.getByText('UNREACHABLE')).toBeInTheDocument();

    // Failed announcements.
    const announcement = screen.getByTestId('failed-announcement');
    expect(announcement).toHaveTextContent('Dinner is ready');
    expect(announcement).toHaveTextContent('Emergency');
    expect(announcement).toHaveTextContent('Missed: Kitchen');

    // Parked timers.
    const timer = screen.getByTestId('parked-timer');
    expect(timer).toHaveTextContent('Burn the toast');
    expect(timer).toHaveTextContent('execution unreachable');
    expect(timer).toHaveTextContent('Parked');

    // Circuit breakers.
    const breaker = screen.getByTestId('breaker');
    expect(breaker).toHaveTextContent('execution:announce');
    expect(breaker).toHaveTextContent('open - 5/5');

    // Recent audit events.
    const auditEvent = screen.getByTestId('audit-event');
    expect(auditEvent).toHaveTextContent('auth.sign_in');
    expect(auditEvent).toHaveTextContent('alex');
  });

  it('keeps the other sections when one source is down', async () => {
    server.use(
      http.get('/api/admin/health-overview', () =>
        HttpResponse.json({
          ...overviewFixture,
          audit_events: [],
          errors: { audit: 'RuntimeError: logging service answered 503' },
        }),
      ),
    );

    renderWithProviders(<HealthOverviewPanel />);

    expect(await screen.findByTestId('health-overview-panel')).toBeInTheDocument();
    // Await the query's answer, then: the failed section says so...
    expect(await screen.findByTestId('section-error')).toHaveTextContent('logging service answered 503');
    expect(screen.queryByTestId('audit-event')).not.toBeInTheDocument();
    // ...and the rest of the view still renders.
    expect(screen.getByTestId('readiness-board')).toBeInTheDocument();
    expect(screen.getByTestId('failed-announcement')).toBeInTheDocument();
    expect(screen.getByTestId('parked-timer')).toBeInTheDocument();
    expect(screen.getByTestId('breaker')).toBeInTheDocument();
  });
});
