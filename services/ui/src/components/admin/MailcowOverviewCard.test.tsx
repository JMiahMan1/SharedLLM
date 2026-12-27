import { describe, expect, it, vi } from 'vitest';
import { screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import userEvent from '@testing-library/user-event';
import MailcowOverviewCard from './MailcowOverviewCard';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';

const okLogs = { configured: true, kind: 'postfix', ok: true, lines: [] };

const okOverview = {
  configured: true,
  url: 'https://mail.example.com',
  parts: {
    mailboxes: { ok: true, data: { total: 3, active: 2, used_bytes: 99, last_sign_ins: { 'never@mail.invalid': 0, 'casey@mail.invalid': 1766400000 } } },
    domains: { ok: true, data: { total: 1, active: 1 } },
    queue: { ok: true, data: { waiting: 2 } },
    quarantine: { ok: true, data: { held: 3 } },
    services: { ok: true, data: { 'clamd-mailcow': 'running', 'sogo-mailcow': 'stopped' } },
    disk: { ok: true, data: { disk: '/dev/vda1', used: '11G', total: '40G', used_percent: '28%' } },
    version: { ok: true, data: '2026-11' },
  },
};

const okHistory = {
  status: 'SUCCESS',
  period: '90day',
  points: [
    { at: '2026-05-06T08:00:00Z', mailboxes_used: 50, mailboxes_total: 100, mailboxes_active: 40, queue_waiting: 1, quarantine_held: 0, disk_used_percent: 20, disk_used: 1000, disk_total: 5000 },
    { at: '2026-05-06T09:00:00Z', mailboxes_used: 60, mailboxes_total: 100, mailboxes_active: 45, queue_waiting: 2, quarantine_held: 1, disk_used_percent: 25, disk_used: 1200, disk_total: 5000 },
    { at: '2026-05-06T10:00:00Z', mailboxes_used: 70, mailboxes_total: 100, mailboxes_active: 50, queue_waiting: 3, quarantine_held: 2, disk_used_percent: 30, disk_used: 1500, disk_total: 5000 },
  ],
};

// Day history has a distinctive value (111) so the test can prove the period
// was passed through and the data was refetched, not just reformatted.
const dayHistory = {
  status: 'SUCCESS',
  period: 'day',
  points: [
    { at: '2026-05-06T08:00:00Z', mailboxes_used: 111, mailboxes_total: 100, mailboxes_active: 40, queue_waiting: 1, quarantine_held: 0, disk_used_percent: 20, disk_used: 1000, disk_total: 5000 },
    { at: '2026-05-06T09:00:00Z', mailboxes_used: 112, mailboxes_total: 100, mailboxes_active: 45, queue_waiting: 2, quarantine_held: 1, disk_used_percent: 25, disk_used: 1200, disk_total: 5000 },
  ],
};

const emptyHistory = { status: 'SUCCESS', period: '90day', points: [] };

describe('MailcowOverviewCard', () => {
  it('shows the numbers of every part when MailCow answers', async () => {
    server.use(
      http.get('/api/mail/mailcow/overview', () => HttpResponse.json(okOverview)),
      http.get('/api/mail/mailcow/logs', () => HttpResponse.json(okLogs)),
      http.get('/api/mail/mailcow/history', () => HttpResponse.json(emptyHistory)),
    );
    renderWithProviders(<MailcowOverviewCard />);
    expect(await screen.findByText('3 (2 active)')).toBeInTheDocument();
    expect(screen.getByText('99 B')).toBeInTheDocument();
    expect(screen.getByText('1 (1 active)')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument(); // queue waiting
    expect(screen.getByText('3')).toBeInTheDocument(); // quarantine held
    expect(screen.getByText('1 of 2')).toBeInTheDocument(); // services running
    expect(screen.getByText('sogo-mailcow')).toBeInTheDocument(); // the stopped one is named
    expect(screen.getByText('28%')).toBeInTheDocument();
    expect(screen.getByText('11G of 40G')).toBeInTheDocument();
    expect(screen.getByText('2026-11')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  it('shows a failed part with its reason and a Try again button, and the rest still there', async () => {
    server.use(
      http.get('/api/mail/mailcow/overview', () =>
        HttpResponse.json({
          configured: true,
          url: 'https://mail.example.com',
          parts: {
            ...okOverview.parts,
            services: { ok: false, message: 'MailCow said: access denied', hint: 'An admin key is needed for services.' },
          },
        }),
      ),
      http.get('/api/mail/mailcow/logs', () => HttpResponse.json(okLogs)),
      http.get('/api/mail/mailcow/history', () => HttpResponse.json(emptyHistory)),
    );
    renderWithProviders(<MailcowOverviewCard />);
    expect(await screen.findByText('Services unavailable')).toBeInTheDocument();
    expect(screen.getByText('MailCow said: access denied')).toBeInTheDocument();
    expect(screen.getByText('An admin key is needed for services.')).toBeInTheDocument();
    expect(screen.getByText('3 (2 active)')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });

  it('refetches when Try again is pressed', async () => {
    let calls = 0;
    server.use(
      http.get('/api/mail/mailcow/overview', () => {
        calls += 1;
        if (calls === 1) {
          return HttpResponse.json({
            configured: true, url: 'https://mail.example.com',
            parts: { queue: { ok: false, message: 'MailCow said: access denied' } },
          });
        }
        return HttpResponse.json(okOverview);
      }),
      http.get('/api/mail/mailcow/logs', () => HttpResponse.json(okLogs)),
      http.get('/api/mail/mailcow/history', () => HttpResponse.json(emptyHistory)),
    );
    renderWithProviders(<MailcowOverviewCard />);
    expect(await screen.findByText('Mail queue unavailable')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('2')).toBeInTheDocument();
    expect(screen.queryByText('Mail queue unavailable')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  it('asks to connect first when no connection is set up', async () => {
    server.use(
      http.get('/api/mail/mailcow/overview', () => HttpResponse.json({ configured: false, parts: {} })),
      http.get('/api/mail/mailcow/logs', () => HttpResponse.json({ configured: false, kind: 'postfix', lines: [] })),
      http.get('/api/mail/mailcow/history', () => HttpResponse.json(emptyHistory)),
    );
    renderWithProviders(<MailcowOverviewCard />);
    expect(await screen.findByText('Connect MailCow first, then this shows its numbers and history.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  it('says when the whole overview cannot be loaded', async () => {
    server.use(
      http.get('/api/mail/mailcow/overview', () => HttpResponse.json({ detail: 'Only an admin or a parent can see the MailCow overview' }, { status: 403 })),
      http.get('/api/mail/mailcow/logs', () => HttpResponse.json({ configured: false, kind: 'postfix', lines: [] })),
      http.get('/api/mail/mailcow/history', () => HttpResponse.json(emptyHistory)),
    );
    renderWithProviders(<MailcowOverviewCard />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Only an admin or a parent can see the MailCow overview');
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });

  it('shows history charts when data exists', async () => {
    server.use(
      http.get('/api/mail/mailcow/overview', () => HttpResponse.json(okOverview)),
      http.get('/api/mail/mailcow/logs', () => HttpResponse.json(okLogs)),
      http.get('/api/mail/mailcow/history', () => HttpResponse.json(okHistory)),
    );
    renderWithProviders(<MailcowOverviewCard />);
    // Each chart is identified by its testid (the label text also appears in the
    // HealthRangeChart figcaption, so text queries would match multiple elements).
    expect(await screen.findByTestId('mailcow-history-mailboxes-used')).toBeInTheDocument();
    expect(screen.getByTestId('mailcow-history-queue-waiting')).toBeInTheDocument();
    expect(screen.getByTestId('mailcow-history-quarantine-held')).toBeInTheDocument();
    expect(screen.getByTestId('mailcow-history-disk-usage-%')).toBeInTheDocument();
    // Period selector present
    expect(screen.getByTestId('period-day')).toBeInTheDocument();
    expect(screen.getByTestId('period-week')).toBeInTheDocument();
    expect(screen.getByTestId('period-90day')).toBeInTheDocument();
    // 90 days is selected by default
    expect(screen.getByTestId('period-90day')).toHaveAttribute('aria-checked', 'true');
  });

  it('shows "no history yet" when history is empty', async () => {
    server.use(
      http.get('/api/mail/mailcow/overview', () => HttpResponse.json(okOverview)),
      http.get('/api/mail/mailcow/logs', () => HttpResponse.json(okLogs)),
      http.get('/api/mail/mailcow/history', () => HttpResponse.json(emptyHistory)),
    );
    renderWithProviders(<MailcowOverviewCard />);
    expect(await screen.findByText('No MailCow history yet. History is collected once an hour.')).toBeInTheDocument();
  });

  it('switches period when a different period button is clicked', async () => {
    server.use(
      http.get('/api/mail/mailcow/overview', () => HttpResponse.json(okOverview)),
      http.get('/api/mail/mailcow/logs', () => HttpResponse.json(okLogs)),
      http.get('/api/mail/mailcow/history', ({ request }) => {
        const url = new URL(request.url);
        const period = url.searchParams.get('period') || '90day';
        return HttpResponse.json(period === 'day' ? dayHistory : okHistory);
      }),
    );
    renderWithProviders(<MailcowOverviewCard />);
    // 90-day shows 3 bars (one per point); the chart testid confirms it rendered.
    const mailboxesChart = await screen.findByTestId('mailcow-history-mailboxes-used');
    expect(mailboxesChart.querySelectorAll('[data-testid^="health-range-bar-"]')).toHaveLength(3);
    await userEvent.click(screen.getByTestId('period-day'));
    expect(screen.getByTestId('period-day')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByTestId('period-90day')).toHaveAttribute('aria-checked', 'false');
    // Day refetched with period=day: 2 bars (dayHistory has 2 points), proving the
    // period was passed through and the data was refetched, not just reformatted.
    await vi.waitFor(() => {
      const chart = screen.getByTestId('mailcow-history-mailboxes-used');
      expect(chart.querySelectorAll('[data-testid^="health-range-bar-"]')).toHaveLength(2);
    });
  });
});
