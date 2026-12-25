import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import FamilyPhotos from '../components/memories/FamilyPhotos';
import { renderWithProviders } from './render';
import { server } from './setup';

const at = (day: string) => Date.parse(`${day}T23:30:00Z`) / 1000;
const photo = (id: number, day: string, source = 'family') => ({ id, source, name: `${id}.jpg`, taken: at(day) });
const page = (more: object) => ({
  sources: { family: { state: 'ready', count: 2, message: '' } }, total: 2, months: [], offset: 0, next_offset: null, photos: [], on_this_day: [], ...more,
});

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => 'blob:photo');
  URL.revokeObjectURL = vi.fn();
  server.use(http.get('/api/memories/photos/:source/:id', () => new HttpResponse(new Uint8Array([1]), { headers: { 'Content-Type': 'image/jpeg' } })));
});

describe('Family photos', () => {
  it('groups by the month on the camera, whatever the time zone here', async () => {
    server.use(http.get('/api/memories/photos', () => HttpResponse.json(page({ photos: [photo(1, '2024-08-31'), photo(2, '2023-12-31')] }))));
    renderWithProviders(<FamilyPhotos />);
    expect(await screen.findByRole('heading', { name: 'August 2024' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'December 2023' })).toBeInTheDocument();
    // One account: nothing to choose between.
    expect(screen.queryByRole('group', { name: 'Whose photos' })).toBeNull();
  });

  it('says when an account cannot be reached, still shows the other, and asks again', async () => {
    let down = true;
    server.use(http.get('/api/memories/photos', () => HttpResponse.json(page({
      sources: { family: { state: 'ready', count: 1, message: '' }, mine: down ? { state: 'unavailable', count: 0, message: 'Nextcloud refused the login.' } : { state: 'ready', count: 1, message: '' } },
      photos: down ? [photo(1, '2024-08-01')] : [photo(1, '2024-08-01'), photo(2, '2024-08-02', 'mine')],
    }))));
    renderWithProviders(<FamilyPhotos />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Your own photos cannot be shown right now. Nextcloud refused the login.');
    expect(screen.getAllByTestId('memory-photo')).toHaveLength(1);
    down = false;
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(screen.getAllByTestId('memory-photo')).toHaveLength(2));
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('says it is looking the first time, not that there is nothing', async () => {
    server.use(http.get('/api/memories/photos', () => HttpResponse.json(page({ sources: { family: { state: 'loading', count: 0, message: '' } }, total: 0 }))));
    renderWithProviders(<FamilyPhotos />);
    expect(await screen.findByText(/The first time takes about a minute/)).toBeInTheDocument();
    expect(screen.queryByText(/No photos yet/)).toBeNull();
  });
});
