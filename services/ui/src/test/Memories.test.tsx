import { describe, it, expect } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import Memories from '../pages/Memories';
import { renderWithProviders } from './render';
import { server } from './setup';

describe('Memories page', () => {
  it('shows family awards from the stars ledger', async () => {
    server.use(
      http.get('/api/geo/awards', () =>
        HttpResponse.json({
          user_id: 'alex',
          stars: 5,
          awards: [
            { stars: 2, balance: 5, reason: 'game', note: 'Won family trivia', granted_by: 'dad', at: 1715000000 },
            { stars: 3, balance: 3, reason: 'chore', note: 'Helped with dishes', granted_by: 'mom', at: 1714900000 },
          ],
        })
      ),
    );

    renderWithProviders(<Memories />);

    expect(await screen.findByTestId('memories-page')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Memories & awards' })).toBeInTheDocument();

    const awards = await screen.findByTestId('family-awards');
    await waitFor(() => expect(awards).toHaveTextContent('5 stars'));
    expect(awards).toHaveTextContent('Awards from the stars ledger');

    const items = await screen.findAllByTestId('award-item');
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent('+2 stars');
    expect(items[0]).toHaveTextContent('Game');
    expect(items[0]).toHaveTextContent('Won family trivia');
    expect(items[0]).toHaveTextContent('From dad');
    expect(items[1]).toHaveTextContent('+3 stars');
    expect(items[1]).toHaveTextContent('Chore');
  });

  it('shows an empty awards state', async () => {
    server.use(
      http.get('/api/geo/awards', () =>
        HttpResponse.json({ user_id: 'alex', stars: 0, awards: [] })
      ),
    );

    renderWithProviders(<Memories />);

    expect(await screen.findByTestId('family-awards')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('No awards yet')).toBeInTheDocument());
  });

  it('shows unavailable state when awards cannot load', async () => {
    server.use(
      http.get('/api/geo/awards', () => new HttpResponse(null, { status: 500 })),
    );

    renderWithProviders(<Memories />);

    await waitFor(() => expect(screen.getByText('Awards are unavailable right now.')).toBeInTheDocument());
  });

  it('never asks for or shows anything of Beloved, not even to a parent who has it', async () => {
    const asked: string[] = [];
    const listen = ({ request }: { request: Request }) => { asked.push(new URL(request.url).pathname); };
    server.events.on('request:start', listen);
    server.use(
      http.get('/api/private-chat/status', () => HttpResponse.json({
        enabled: true, eligible: true, partners: [], chats: [{ token: 'ours', beloved: true, partner_name: 'Sam' }],
      })),
    );
    renderWithProviders(<Memories />);
    await screen.findByTestId('family-awards');
    await waitFor(() => expect(asked).toContain('/api/geo/awards'));
    await waitFor(() => expect(asked).toContain('/api/memories/photos'));
    expect(asked.filter((path) => /private-chat|beloved/i.test(path))).toEqual([]);
    expect(screen.getByTestId('memories-page')).not.toHaveTextContent(/beloved|private|unlock/i);
    server.events.removeListener('request:start', listen);
  });

  it('has no Beloved or private chat code behind it, only shared parts', () => {
    const sources = import.meta.glob(['../pages/Memories.tsx', '../components/memories/*.tsx'], { query: '?raw', import: 'default', eager: true });
    expect(Object.keys(sources).length).toBeGreaterThan(2);
    for (const [file, text] of Object.entries(sources)) {
      expect(String(text).match(/from '[^']*(private|beloved)[^']*'/i), file).toBeNull();
    }
  });

  const photo = (id: number, source: 'family' | 'mine', more = {}) => ({ id, source, name: `${id}.jpg`, taken: 1703433600, ...more });
  const picture = http.get('/api/memories/photos/:source/:id', () => new HttpResponse(new Blob(['x'], { type: 'image/jpeg' })));
  const two = { family: { state: 'ready', count: 1, message: '' }, mine: { state: 'ready', count: 2, message: '' } };

  it('keeps what somebody wrote when it could not be sent, and shows it once it was', async () => {
    const user = userEvent.setup();
    let works = false;
    server.use(
      picture,
      http.get('/api/memories/stories', () => HttpResponse.json({ sources: {}, hidden: [], stories: [
        { id: 'day', title: 'On this day', subtitle: '2023', pictures: [photo(1, 'family')] }] })),
      http.get('/api/memories/photos/family/1/marks', () => HttpResponse.json({ hearts: ['Molly', 'Sam'], hearted: false, words: [] })),
      http.post('/api/memories/photos/family/1/words', () => (works
        ? HttpResponse.json({ hearts: [], hearted: false, words: [{ id: 1, name: 'Sam', text: 'So small!', at: 1766600000, may_erase: true }] })
        : HttpResponse.json({ detail: 'Nope' }, { status: 502 }))),
    );
    renderWithProviders(<Memories />);
    await user.click(await screen.findByTestId('memory-story'));
    await user.click(screen.getByRole('button', { name: 'Write something' }));
    expect(await screen.findByText('Loved by Molly and Sam')).toBeInTheDocument();
    const field = screen.getByRole('textbox', { name: 'Write something about this photo' });
    await user.type(field, 'So small!');
    await user.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Add' })).toBeEnabled());
    expect(field).toHaveValue('So small!');
    works = true;
    await user.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByRole('button', { name: 'Take back: So small!' })).toBeInTheDocument();
    expect(field).toHaveValue('');
  });

  it('adds pictures to the own account and says why one was not added', async () => {
    const user = userEvent.setup();
    const sent: string[] = [];
    server.use(
      picture,
      http.get('/api/memories/photos', () => HttpResponse.json({ sources: two, total: 0, months: [], offset: 0, next_offset: null, photos: [], on_this_day: [] })),
      http.post('/api/memories/photos/mine', ({ request }) => {
        const name = new URL(request.url).searchParams.get('name') ?? '';
        sent.push(`${name} ${request.headers.get('content-type')}`);
        return name === 'c.jpg' ? HttpResponse.json({ detail: 'This Nextcloud account is full.' }, { status: 507 }) : HttpResponse.json({ new: name === 'a.heic' });
      }),
    );
    renderWithProviders(<Memories />);
    await user.upload(await screen.findByTestId('add-photos-input'), [
      new File(['1'], 'a.heic', { type: 'image/heic' }), new File(['2'], 'b.jpg', { type: 'image/jpeg' }), new File(['3'], 'c.jpg', { type: 'image/jpeg' })]);
    const outcome = await screen.findByTestId('add-photos-outcome');
    expect(outcome).toHaveTextContent('1 photo added to your own Nextcloud');
    expect(outcome).toHaveTextContent('1 photo was there already');
    expect(outcome).toHaveTextContent('1 photo not added. This Nextcloud account is full.');
    expect(sent.slice(0, 3)).toEqual(['a.heic image/heic', 'b.jpg image/jpeg', 'c.jpg image/jpeg']);
  });

  it('shares only chosen own pictures, and leaves what failed chosen', async () => {
    const user = userEvent.setup();
    const shared: string[] = [];
    let broken = true;
    server.use(
      picture,
      http.get('/api/memories/photos', ({ request }) => {
        const mine = new URL(request.url).searchParams.get('source') === 'mine';
        const photos = mine ? [photo(2, 'mine'), photo(3, 'mine')] : [photo(1, 'family'), photo(2, 'mine'), photo(3, 'mine')];
        return HttpResponse.json({ sources: two, total: 3, months: [], offset: 0, next_offset: null, photos, on_this_day: [] });
      }),
      http.post('/api/memories/photos/mine/:id/share', ({ params }) => {
        if (params.id === '3' && broken) return HttpResponse.json({ detail: 'Not now' }, { status: 502 });
        shared.push(String(params.id));
        return HttpResponse.json({ new: true });
      }),
    );
    renderWithProviders(<Memories />);
    await user.click(await screen.findByTestId('choose-to-share'));
    await waitFor(() => expect(screen.getAllByTestId('memory-photo')).toHaveLength(2));
    expect(shared).toEqual([]);
    for (const tile of screen.getAllByTestId('memory-photo')) await user.click(tile);
    await user.click(screen.getByRole('button', { name: 'Share' }));
    await waitFor(() => expect(screen.getByTestId('share-bar')).toHaveTextContent('1 chosen'));
    expect(shared).toEqual(['2']);
    broken = false;
    await user.click(await screen.findByRole('button', { name: 'Share' }));
    await waitFor(() => expect(screen.queryByTestId('share-bar')).toBeNull());
    expect(shared).toEqual(['2', '3']);
  });
});
