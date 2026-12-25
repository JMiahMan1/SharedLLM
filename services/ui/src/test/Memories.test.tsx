import { describe, it, expect } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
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
});
