import { describe, expect, it } from 'vitest';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import Changelog from '../pages/Changelog';
import { renderWithProviders } from './render';
import { server } from './setup';

const change = (n: number, details: string[] = []) => ({ sha: `sha${n}`, pr: n, title: `Change number ${n}`, details, services: ['ui', 'homehub'], at: '2026-01-02T03:04:05Z' });
const deploy = (id: string, more = {}) => ({ id, at: '2026-01-02T03:04:05Z', sha: 'abc', outcome: 'ok', services: ['ui'], changes: [change(1, ['It now does this.'])], reason: '', ...more });

describe('Changelog', () => {
  it('names the parts of the house and opens a change for its details', async () => {
    server.use(http.get('/api/changelog', () => HttpResponse.json({ deploys: [deploy('deploy-a')], more: false })));
    renderWithProviders(<Changelog />);
    const entry = await screen.findByTestId('changelog-deploy');
    expect(entry).toHaveAttribute('data-focus-id', 'deploy-a');
    expect(entry).toHaveTextContent('Smart home');
    expect(screen.queryByText('It now does this.')).toBeNull();
    fireEvent.click(within(entry).getByRole('button', { name: /Change number 1/ }));
    expect(screen.getByText('It now does this.')).toBeInTheDocument();
  });

  it('folds a long day and says why a deploy failed', async () => {
    server.use(http.get('/api/changelog', () => HttpResponse.json({ deploys: [
      deploy('deploy-b', { outcome: 'failed', changes: [], reason: 'No room on the disk' }),
      deploy('deploy-a', { changes: Array.from({ length: 9 }, (_, i) => change(i)) }),
    ], more: false })));
    renderWithProviders(<Changelog />);
    expect(await screen.findByText('Deploy failed')).toBeInTheDocument();
    expect(screen.getByText('No room on the disk')).toBeInTheDocument();
    expect(screen.queryByText('Change number 8')).toBeNull();
    fireEvent.click(screen.getByText('Show all 9 changes'));
    expect(screen.getByText('Change number 8')).toBeInTheDocument();
  });

  it('loads older updates after the last one shown', async () => {
    server.use(http.get('/api/changelog', ({ request }) => (new URL(request.url).searchParams.get('before') === 'deploy-b'
      ? HttpResponse.json({ deploys: [deploy('deploy-a')], more: false })
      : HttpResponse.json({ deploys: [deploy('deploy-b')], more: true }))));
    renderWithProviders(<Changelog />);
    fireEvent.click(await screen.findByText('Show older updates'));
    await waitFor(() => expect(screen.getAllByTestId('changelog-deploy')).toHaveLength(2));
    expect(screen.queryByText('Show older updates')).toBeNull();
  });
});
