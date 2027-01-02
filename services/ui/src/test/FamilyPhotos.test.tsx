import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';

vi.mock('react-hot-toast', () => ({
  default: { success: vi.fn(), error: vi.fn() },
}));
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

  const frames = [
    { id: 'f1', name: 'Living room', paired: true, last_result: '', last_error: '', last_sent_at: null },
    { id: 'f2', name: 'Grandma', paired: false, last_result: '', last_error: '', last_sent_at: null },
  ];
  const twoPhotosPlusVideo = page({ photos: [photo(1, '2024-08-31'), photo(2, '2024-08-30'), { id: 3, source: 'family', name: '3.mp4', taken: at('2024-08-29'), video: true }] });

  it('sends a whole selection to the frame with a caption and skips videos', async () => {
    const posts: Array<Record<string, unknown>> = [];
    server.use(
      http.get('/api/frames', () => HttpResponse.json({ frames })),
      http.get('/api/memories/photos', () => HttpResponse.json(twoPhotosPlusVideo)),
      http.post('/api/frames/f1/memories', async ({ request }) => {
        posts.push(await request.json() as Record<string, unknown>);
        return HttpResponse.json({ status: 'sent' });
      }),
    );
    renderWithProviders(<FamilyPhotos />);
    fireEvent.click(await screen.findByTestId('choose-for-frame'));
    expect(screen.getByTestId('frame-send-bar')).toBeInTheDocument();
    // The one paired frame is pre-selected.
    expect(screen.getByLabelText('Picture frame')).toHaveValue('f1');
    fireEvent.change(screen.getByLabelText('Caption'), { target: { value: 'Holiday' } });
    fireEvent.click(screen.getAllByTestId('memory-photo')[0]);
    fireEvent.click(screen.getAllByTestId('memory-photo')[1]);
    // The video can be chosen too, but must not be sent.
    fireEvent.click(screen.getAllByTestId('memory-photo')[2]);
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts).toEqual([
      { source: 'family', file_id: 1, caption: 'Holiday' },
      { source: 'family', file_id: 2, caption: 'Holiday' },
    ]);
    const toast = (await import('react-hot-toast')).default;
    expect(toast.success).toHaveBeenCalledWith('2 photos sent to Living room. (1 video skipped)');
    expect(toast.error).not.toHaveBeenCalled();
  });

  it('says a selection will wait when the frame is off, and sends no caption field when left empty', async () => {
    const posts: Array<Record<string, unknown>> = [];
    server.use(
      http.get('/api/frames', () => HttpResponse.json({ frames })),
      http.get('/api/memories/photos', () => HttpResponse.json(page({ photos: [photo(1, '2024-08-31'), photo(2, '2024-08-30')] }))),
      http.post('/api/frames/f1/memories', async ({ request }) => {
        posts.push(await request.json() as Record<string, unknown>);
        return HttpResponse.json({ status: 'queued' });
      }),
    );
    renderWithProviders(<FamilyPhotos />);
    fireEvent.click(await screen.findByTestId('choose-for-frame'));
    fireEvent.click(screen.getAllByTestId('memory-photo')[0]);
    fireEvent.click(screen.getAllByTestId('memory-photo')[1]);
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts).toEqual([{ source: 'family', file_id: 1 }, { source: 'family', file_id: 2 }]);
    const toast = (await import('react-hot-toast')).default;
    expect(toast.success).toHaveBeenCalledWith('Living room is off right now. 2 photos will be sent when it is on again.');
  });

  it('narrows the photos to the ones whose kept description matches the search', async () => {
    const asks: Array<Record<string, string>> = [];
    server.use(
      http.get('/api/memories/photos', () => HttpResponse.json(page({ photos: [photo(1, '2024-08-31'), photo(2, '2024-08-30')] }))),
      http.get('/api/videos/photo-metadata/search', ({ request }) => {
        asks.push(Object.fromEntries(new URL(request.url).searchParams));
        const results = new URL(request.url).searchParams.get('q') === 'hat'
          ? [{ key: 'family:1', description: 'a woman in a red hat', at: 1 }]
          : [];
        return HttpResponse.json({ status: 'SUCCESS', store: 'memories', results, total: results.length });
      }),
    );
    renderWithProviders(<FamilyPhotos />);
    await waitFor(() => expect(screen.getAllByTestId('memory-photo')).toHaveLength(2));
    fireEvent.change(screen.getByTestId('family-photos-search'), { target: { value: 'hat' } });
    await waitFor(() => expect(asks).toEqual([{ store: 'memories', q: 'hat', limit: '200' }]));
    await waitFor(() => expect(screen.getAllByTestId('memory-photo')).toHaveLength(1));
    expect(screen.queryByTestId('family-photos-search-empty')).toBeNull();
    fireEvent.change(screen.getByTestId('family-photos-search'), { target: { value: 'zzz' } });
    await waitFor(() => expect(screen.getByTestId('family-photos-search-empty')).toBeInTheDocument());
  });

  it('describes the photos on screen once through the analyze endpoint', async () => {
    const bodies: Array<Record<string, unknown>> = [];
    server.use(
      http.get('/api/memories/photos', () => HttpResponse.json(page({ photos: [photo(1, '2024-08-31'), photo(2, '2024-08-30'), { id: 3, source: 'family', name: '3.mp4', taken: at('2024-08-29'), video: true }] }))),
      http.post('/api/videos/analyze-photos', async ({ request }) => {
        bodies.push(await request.json() as Record<string, unknown>);
        return HttpResponse.json({ status: 'SUCCESS', store: 'memories', photos: [], names: [], cast: 'auto' });
      }),
    );
    renderWithProviders(<FamilyPhotos />);
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ images: [expect.any(String), expect.any(String)], keys: ['family:1', 'family:2'], store: 'memories' });
  });
});
