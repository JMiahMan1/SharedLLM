import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import KaraokeTVStage from '../features/media/components/KaraokeTVStage';
import { renderWithProviders } from './render';
import { server } from './setup';

vi.mock('../lib/mediaToken', () => ({
  useMediaToken: () => null,
}));

const queue = {
  result: [
    {
      queue_item_id: 'q1',
      name: 'Song One',
      duration: 120,
      media_item: {
        uri: 'track:1',
        name: 'Song One',
        artists: [{ name: 'Artist A' }],
        album: { name: 'Album' },
        duration: 120,
        image: null,
      },
    },
    {
      queue_item_id: 'q2',
      name: 'Song Two',
      duration: 100,
      media_item: {
        uri: 'track:2',
        name: 'Song Two',
        artists: [{ name: 'Artist B' }],
        album: { name: 'Album' },
        duration: 100,
        image: null,
      },
    },
  ],
};

describe('KaraokeTVStage lyrics', () => {
  beforeEach(() => {
    server.use(
      http.post('/api/karaoke/queue', () => HttpResponse.json(queue)),
      http.post('/execute/mass/command', () =>
        HttpResponse.json({
          result: {
            current_index: 0,
            state: 'playing',
            elapsed_seconds: 5,
            duration: 120,
            volume_level: 1,
            muted: false,
            shuffle: false,
            repeat: 'off',
          },
        }),
      ),
    );
  });

  it('shows unsynced lyrics text when MA returns lines without timestamps', async () => {
    server.use(
      http.post('/api/karaoke/lyrics', () =>
        HttpResponse.json({
          success: true,
          lyrics: [
            { time: 0, text: 'Row row row your boat' },
            { time: 0, text: 'Gently down the stream' },
          ],
          synced: false,
        }),
      ),
    );

    renderWithProviders(<KaraokeTVStage />, { route: '/tv/karaoke?queue=q-main&track=track:1' });

    expect(await screen.findByText('Row row row your boat')).toBeInTheDocument();
    expect(screen.getByText('Gently down the stream')).toBeInTheDocument();
    expect(screen.queryByText('Lyrics not available for this track')).not.toBeInTheDocument();
  });

  it('clears previous lyrics when the next track has no lyrics', async () => {
    server.use(
      http.post('/api/karaoke/lyrics', async ({ request }) => {
        const body = (await request.json()) as { track_uri?: string };
        if (body.track_uri === 'track:1') {
          return HttpResponse.json({
            success: true,
            lyrics: [{ time: 0, text: 'Old song line' }],
            synced: false,
          });
        }
        return HttpResponse.json({ success: true, lyrics: null, synced: false, message: 'Lyrics not available from Music Assistant yet. External lyrics provider needed.' });
      }),
    );

    const user = userEvent.setup();
    renderWithProviders(<KaraokeTVStage />, { route: '/tv/karaoke?queue=q-main&track=track:1' });

    expect(await screen.findByText('Old song line')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /Song Two/i }));

    await waitFor(() => {
      expect(screen.queryByText('Old song line')).not.toBeInTheDocument();
    });
    expect(screen.getByText('Lyrics not available for this track')).toBeInTheDocument();
  });
});
