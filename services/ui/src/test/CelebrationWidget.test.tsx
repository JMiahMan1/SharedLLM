import { describe, expect, it } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import CelebrationWidget from '../components/family/CelebrationWidget';
import { renderWithProviders } from './render';
import { server } from './setup';

const SEASON = { id: 'harvest', name: 'Harvest', kind: 'seasonal', date: '2026-10-05', days_until: 1, source: 'config',
  announce: { text: 'Happy Harvest!' }, decoration_scenes: [{ domain: 'scene', service: 'turn_on' }] };
const BIRTHDAY = { id: 'calendar-1', name: "Sky's birthday", kind: 'birthday', date: '2026-10-09', days_until: 5, source: 'calendar',
  announce: { text: 'Happy Birthday, Sky!' }, decoration_scenes: [] };

describe('CelebrationWidget', () => {
  it('announces a calendar birthday only after a yes', async () => {
    const posts: string[] = [];
    server.use(
      http.get('/api/celebrations/cards', () => HttpResponse.json({ cards: [SEASON, BIRTHDAY] })),
      http.post('/api/celebrations/cards/:id/:action', ({ request }) => {
        const url = new URL(request.url);
        posts.push(url.pathname + url.search);
        return HttpResponse.json({ ok: true });
      }),
    );
    renderWithProviders(<CelebrationWidget />);
    const tile = await screen.findByTestId('family-widget-celebration');
    expect(tile).toHaveTextContent('Tomorrow');
    fireEvent.click(tile);
    expect(await screen.findAllByText('Decorate')).toHaveLength(1);
    fireEvent.click(screen.getAllByText('Announce')[1]);
    await screen.findByText('Say this on the speakers at home?');
    expect(posts).toEqual([]);
    fireEvent.click(screen.getAllByRole('button', { name: 'Announce' }).at(-1)!);
    await waitFor(() => expect(posts).toEqual(['/api/celebrations/cards/calendar-1/announce?include_calendar=true']));
  });

  it('still shows the seasons when the calendar cannot be read', async () => {
    server.use(http.get('/api/celebrations/cards', ({ request }) =>
      (new URL(request.url).searchParams.get('include_calendar') === 'true'
        ? HttpResponse.json({ detail: 'no calendar' }, { status: 502 })
        : HttpResponse.json({ cards: [SEASON] }))));
    renderWithProviders(<CelebrationWidget />);
    expect(await screen.findByTestId('family-widget-celebration')).toHaveTextContent('Harvest');
  });
});
