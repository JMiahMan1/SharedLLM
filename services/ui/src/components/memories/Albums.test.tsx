import { describe, expect, it } from 'vitest';
import { screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { AlbumsRow } from './Albums';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/setup';

describe('AlbumsRow', () => {
  it('shows a friendly empty state when there are no albums', async () => {
    server.use(
      http.get('/api/memories/albums', () => HttpResponse.json({ albums: [] })),
    );
    renderWithProviders(<AlbumsRow onOpen={() => {}} />);
    expect(await screen.findByText('Make an album to keep favorite photos together.')).toBeInTheDocument();
  });

  it('shows album titles', async () => {
    server.use(
      http.get('/api/memories/albums', () => HttpResponse.json({
        albums: [{ id: 1, title: 'Summer trip', maker: 'alex', at: 1, photo_count: 3 }],
      })),
    );
    renderWithProviders(<AlbumsRow onOpen={() => {}} />);
    expect(await screen.findByText('Summer trip')).toBeInTheDocument();
    expect(screen.getByText('3 photos')).toBeInTheDocument();
  });
});
