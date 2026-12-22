import { describe, it, expect } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import FamilyDashboardWidgets from '../components/family/FamilyDashboardWidgets';
import { renderWithProviders } from './render';
import { server } from './setup';

function futureEvent(hoursAhead: number) {
  return new Date(Date.now() + hoursAhead * 3_600_000).toISOString();
}

function messageDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  const hour24 = date.getHours();
  const hour = hour24 % 12 || 12;
  const minute = String(date.getMinutes()).padStart(2, '0');
  const period = hour24 >= 12 ? 'PM' : 'AM';
  return `${year}-${month}-${day} ${String(hour).padStart(2, '0')}:${minute} ${period}`;
}

describe('FamilyDashboardWidgets', () => {
  it('shows chores, stars, the next event and the daily verse with links to their full views', async () => {
    server.use(
      http.get('/api/integrations/skylight/chores', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          chores: [
            { id: '1', title: 'Feed the dog', completed: true },
            { id: '2', title: 'Take out the trash', completed: false },
          ],
        })
      ),
      http.get('/api/geo/stars', () =>
        HttpResponse.json({ user_id: 'default', stars: 7, grants: [] })
      ),
      http.get('/api/communication/calendar/events', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          events: [
            { summary: 'Later dentist visit', start_time: futureEvent(5) },
            { summary: 'Family dinner', start_time: futureEvent(2) },
            { summary: 'Past picnic', start_time: futureEvent(-2) },
          ],
        })
      ),
      http.get('/api/bible/daily', () =>
        HttpResponse.json({
          day: '2026-05-06',
          verse_of_day: {
            reference: 'John 3:16',
            text: 'For God so loved the world.',
          },
          devotional: { entry: null },
          sources: [],
        })
      ),
      http.get('/api/geo/allowances', () =>
        HttpResponse.json({
          rules: [
            { id: 'r1', user_id: 'sam', stars: 5, frequency: 'weekly', day_of_week: 5, note: 'Allowance', enabled: true, created_at: 1, updated_at: 1 },
          ],
          today: '2026-05-06',
        })
      ),
    );

    renderWithProviders(<FamilyDashboardWidgets />);

    const widgets = await screen.findByTestId('family-dashboard-widgets');
    expect(widgets).toHaveAccessibleName('Family dashboard');

    const chores = await screen.findByTestId('family-widget-chores');
    await waitFor(() => expect(chores).toHaveTextContent('1/2 done'));
    expect(chores).toHaveTextContent('Take out the trash');
    expect(chores).toHaveAttribute('href', '/');

    const stars = screen.getByTestId('family-widget-stars');
    await waitFor(() => expect(stars).toHaveTextContent('7 stars'));
    expect(stars).toHaveAttribute('href', '/fitness');

    const allowance = screen.getByTestId('family-widget-allowance');
    await waitFor(() => expect(allowance).toHaveTextContent('5 stars weekly'));
    expect(allowance).toHaveTextContent('Every Saturday');
    expect(allowance).toHaveAttribute('href', '/fitness');

    const event = screen.getByTestId('family-widget-event');
    await waitFor(() => expect(event).toHaveTextContent('Family dinner'));
    expect(event).not.toHaveTextContent('Past picnic');
    expect(event).not.toHaveTextContent('Later dentist visit');
    expect(event).toHaveAttribute('href', '/calendar');

    const verse = screen.getByTestId('family-widget-verse');
    await waitFor(() => expect(verse).toHaveTextContent('John 3:16'));
    expect(verse).toHaveTextContent('For God so loved the world.');
    expect(verse).toHaveAttribute('href', '/bible?ref=John%203%3A16');
  });

  it('handles empty results and calendar message lines without breaking', async () => {
    const soon = new Date(Date.now() + 2 * 3_600_000);
    server.use(
      http.get('/api/integrations/skylight/chores', () =>
        HttpResponse.json({ status: 'SUCCESS', chores: [] })
      ),
      http.get('/api/geo/stars', () =>
        HttpResponse.json({ user_id: 'default', stars: 0, grants: [] })
      ),
      http.get('/api/communication/calendar/events', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          message: `Upcoming Events:\n- [${messageDate(soon)}] Story time (Library)`,
        })
      ),
      http.get('/api/bible/daily', () =>
        HttpResponse.json({
          day: '2026-05-06',
          verse_of_day: { error: 'Bible corpus not imported' },
          devotional: { entry: null },
          sources: [],
        })
      ),
      http.get('/api/geo/allowances', () =>
        HttpResponse.json({ rules: [], today: '2026-05-06' })
      ),
    );

    renderWithProviders(<FamilyDashboardWidgets />);

    await waitFor(() => {
      expect(screen.getByTestId('family-widget-chores')).toHaveTextContent('No chores today');
      expect(screen.getByTestId('family-widget-stars')).toHaveTextContent('0 stars');
      expect(screen.getByTestId('family-widget-allowance')).toHaveTextContent('No allowance set');
      expect(screen.getByTestId('family-widget-event')).toHaveTextContent('Story time');
      expect(screen.getByTestId('family-widget-verse')).toHaveTextContent('No verse today');
    });
    expect(screen.getByTestId('family-widget-verse')).toHaveAttribute('href', '/bible');
  });

  it('shows unavailable states when the APIs fail', async () => {
    server.use(
      http.get('/api/integrations/skylight/chores', () =>
        HttpResponse.json({ status: 'FAILURE', message: 'Skylight offline' })
      ),
      http.get('/api/geo/stars', () => new HttpResponse(null, { status: 404 })),
      http.get('/api/communication/calendar/events', () =>
        HttpResponse.json({ status: 'FAILURE', message: 'Calendar offline' })
      ),
      http.get('/api/bible/daily', () => new HttpResponse(null, { status: 404 })),
      http.get('/api/geo/allowances', () => new HttpResponse(null, { status: 404 }))
    );

    renderWithProviders(<FamilyDashboardWidgets />);

    await waitFor(() => {
      for (const key of ['chores', 'stars', 'allowance', 'event', 'verse']) {
        expect(screen.getByTestId(`family-widget-${key}`)).toHaveTextContent('Unavailable');
      }
    });
  });
});
