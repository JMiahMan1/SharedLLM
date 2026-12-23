import { describe, it, expect, beforeEach } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import CalendarApp from './CalendarApp';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';

const ymd = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

const at = (days: number, hour: number) => {
  const d = new Date();
  d.setDate(d.getDate() + days);
  d.setHours(hour, 0, 0, 0);
  return d.toISOString();
};

const integrations = [
  { type: 'nextcloud', enabled: true, writable: true, provides_calendar: true, available: true },
  { type: 'ical', enabled: true, writable: false, provides_calendar: true, available: true },
];

describe('CalendarApp', () => {
  let reads: URLSearchParams[];
  let updates: Array<Record<string, unknown>>;

  beforeEach(() => {
    reads = [];
    updates = [];
    server.use(
      http.get('/api/calendar/settings', () => HttpResponse.json({ status: 'SUCCESS', settings: {} })),
      http.get('/api/communication/calendar/events', ({ request }) => {
        reads.push(new URL(request.url).searchParams);
        return HttpResponse.json({
          status: 'SUCCESS',
          service: 'calendar_read',
          detail: { integrations, default: 'nextcloud' },
          events: [
            { id: 'uid-dentist', integration: 'nextcloud', summary: 'Dentist', start_time: at(1, 9), end_time: at(1, 10), calendar: 'Personal' },
            { integration: 'ical', summary: 'School holiday', start_time: at(2, 9), calendar: 'ical' },
          ],
        });
      }),
      http.put('/api/communication/calendar/events', async ({ request }) => {
        updates.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ status: 'SUCCESS', message: 'Updated the event.' });
      }),
    );
  });

  it('loads the days on screen, and the month grid when it is chosen', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CalendarApp />);

    await waitFor(() => expect(reads.length).toBeGreaterThan(0));
    // Agenda: 60 days from today (the server default was only the next week).
    const today = new Date();
    const in60 = new Date(today);
    in60.setDate(today.getDate() + 60);
    expect(reads[0].get('start')).toBe(ymd(today));
    expect(reads[0].get('end')).toBe(ymd(in60));

    await user.click(screen.getByRole('button', { name: 'Month' }));
    await waitFor(() => expect(reads.length).toBeGreaterThan(1));
    const first = new Date(today.getFullYear(), today.getMonth(), 1);
    first.setDate(first.getDate() - first.getDay());
    expect(reads[reads.length - 1].get('start')).toBe(ymd(first));
  });

  it('edits one event by its id and leaves an untouched time alone', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CalendarApp />);

    await user.click(await screen.findByRole('button', { name: /dentist/i }));
    const title = await screen.findByLabelText('Title');
    await user.clear(title);
    await user.type(title, 'Dentist (Leo)');
    await user.click(screen.getByRole('button', { name: /save/i }));

    await waitFor(() => expect(updates).toHaveLength(1));
    expect(updates[0]).toMatchObject({ event_id: 'uid-dentist', integration: 'nextcloud', summary: 'Dentist (Leo)' });
    // Not a title search (that renamed every event sharing a word with it).
    expect(updates[0]).not.toHaveProperty('query');
    expect(updates[0]).not.toHaveProperty('start_time');
  });

  it('lets a written time through but refuses an impossible one', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CalendarApp />);

    await user.click(await screen.findByRole('button', { name: /dentist/i }));
    const dialog = await screen.findByRole('dialog');
    const when = within(dialog).getByLabelText('When');
    const save = within(dialog).getByRole('button', { name: /save/i });

    // Free text is dateparser's job; the client must not over-police it.
    await user.clear(when);
    await user.type(when, 'Friday 3pm');
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument();
    expect(save).toBeEnabled();

    // A well-formed but impossible date used to need a server round trip.
    await user.clear(when);
    await user.type(when, '2026-02-31 10:00');
    expect(within(dialog).getByRole('alert')).toHaveTextContent(/does not exist/i);
    expect(save).toBeDisabled();
    expect(updates).toHaveLength(0);
  });

  it('opens a read-only subscription event without edit or delete', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CalendarApp />);

    await user.click(await screen.findByRole('button', { name: /school holiday/i }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/read-only subscription/i)).toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /delete/i })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /^save$/i })).not.toBeInTheDocument();
  });
  it('sets phone reminders with this device\'s time zone', async () => {
    const saved: Array<Record<string, unknown>> = [];
    server.use(
      http.put('/api/calendar/settings', async ({ request }) => {
        saved.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ status: 'SUCCESS', settings: saved[saved.length - 1] });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<CalendarApp />);

    await user.click(await screen.findByRole('button', { name: /sources/i }));
    const select = screen.getByLabelText('Event reminder') as HTMLSelectElement;
    expect(select.value).toBe('30');
    await user.selectOptions(select, '10');
    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toEqual({ reminder_minutes: 10, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone });
  });
});

describe('CalendarApp sources: private calendars, feed visibility, duplicates', () => {
  const feedUrl = 'https://feeds.example.test/school.ics';
  let saved: Array<Record<string, unknown>>;

  beforeEach(() => {
    saved = [];
    server.use(
      http.get('/api/calendar/settings', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          settings: {
            ical_urls: [feedUrl],
            ical_feed_visibility: {},
            private_calendars: [],
            priority_wins: false,
          },
        })),
      http.put('/api/calendar/settings', async ({ request }) => {
        saved.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ status: 'SUCCESS', settings: saved[saved.length - 1] });
      }),
    );
  });

  it('adds an owner-only private CalDAV connector with its password', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CalendarApp />);

    await user.click(await screen.findByRole('button', { name: /sources/i }));
    await user.selectOptions(screen.getByLabelText('Private calendar provider'), 'mailcow');
    await user.type(screen.getByLabelText('Private calendar host'), 'https://mail.example.test');
    await user.type(screen.getByLabelText('Private calendar username'), 'someone@example.test');
    await user.type(screen.getByLabelText('Private calendar password'), 'app-password');
    await user.click(screen.getByRole('button', { name: /add private calendar/i }));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toEqual({
      private_calendars: [
        { kind: 'mailcow', base_url: 'https://mail.example.test', username: 'someone@example.test', read_only: false, password: 'app-password' },
      ],
    });
  });

  it('refuses to add a private connector without host, username and password', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CalendarApp />);

    await user.click(await screen.findByRole('button', { name: /sources/i }));
    await user.type(screen.getByLabelText('Private calendar host'), 'https://mail.example.test');
    await user.click(screen.getByRole('button', { name: /add private calendar/i }));

    await waitFor(() => expect(saved).toHaveLength(0));
  });

  it('hides an external feed from the household agenda', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CalendarApp />);

    await user.click(await screen.findByRole('button', { name: /sources/i }));
    await user.click(await screen.findByLabelText(`Hide ${feedUrl}`));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toEqual({ ical_feed_visibility: { [feedUrl]: false } });
  });

  it('toggles highest-priority-wins duplicate collapsing', async () => {
    const user = userEvent.setup();
    renderWithProviders(<CalendarApp />);

    await user.click(await screen.findByRole('button', { name: /sources/i }));
    await user.click(await screen.findByLabelText('Highest-priority source wins duplicate events'));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toEqual({ priority_wins: true });
  });
});
