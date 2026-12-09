import { describe, it, expect, beforeEach } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import toast from 'react-hot-toast';
import Notes from '../pages/Notes';
import { renderWithProviders } from './render';
import { server } from './setup';

type ShareCall = { action?: string; path?: string; share_with?: string; can_edit?: boolean; share_id?: string };
type Share = { id: string; with: string; name: string; can_edit: boolean };

/** A fake Nextcloud sharing API holding one note's shares. */
function serveSharing(calls: ShareCall[], people: Array<{ id: string; name: string }>, shares: Share[]) {
  server.use(
    http.post('/api/communication/notes/share', async ({ request }) => {
      const body = (await request.json()) as ShareCall;
      calls.push(body);
      if (body.action === 'people') return HttpResponse.json({ status: 'SUCCESS', message: 'ok', detail: { people } });
      if (body.action === 'add') {
        const who = people.find((p) => p.id === body.share_with)!;
        shares.push({ id: String(shares.length + 20), with: who.id, name: who.name, can_edit: Boolean(body.can_edit) });
        return HttpResponse.json({ status: 'SUCCESS', message: 'Shared.' });
      }
      if (body.action === 'remove') {
        shares.splice(shares.findIndex((s) => s.id === body.share_id), 1);
        return HttpResponse.json({ status: 'SUCCESS', message: 'No longer shared.' });
      }
      return HttpResponse.json({ status: 'SUCCESS', message: 'ok', detail: { shares: [...shares] } });
    }),
  );
}

async function openSharing(user: ReturnType<typeof userEvent.setup>) {
  await user.click(await screen.findByText('Trip ideas'));
  await screen.findByLabelText('Note content');
  await user.click(screen.getByRole('button', { name: 'Share' }));
  return screen.findByTestId('note-share');
}

describe('Note sharing', () => {
  beforeEach(() => {
    localStorage.clear();
    toast.remove();
  });

  it('shares a note with a household member and can stop sharing', async () => {
    const user = userEvent.setup();
    const calls: ShareCall[] = [];
    serveSharing(calls, [{ id: 'household', name: 'Household' }, { id: 'jarvis', name: 'Jarvis' }], []);
    renderWithProviders(<Notes />);

    const panel = await openSharing(user);
    expect(await within(panel).findByText('Only you so far.')).toBeInTheDocument();
    await user.selectOptions(await within(panel).findByLabelText('Share with'), 'household');
    await user.click(within(panel).getByLabelText('Can edit'));
    await user.click(within(panel).getByRole('button', { name: 'Share' }));

    await waitFor(() =>
      expect(calls.find((c) => c.action === 'add')).toMatchObject({
        path: 'Notes/Trip ideas.md',
        share_with: 'household',
        can_edit: false,
      }),
    );
    expect(await within(panel).findByText('Household')).toBeInTheDocument();
    expect(within(panel).getByText(/can view/)).toBeInTheDocument();
    // Someone already shared with is not offered again.
    expect(within(within(panel).getByLabelText('Share with')).queryByRole('option', { name: 'Household' })).toBeNull();

    await user.click(within(panel).getByRole('button', { name: 'Stop sharing with Household' }));
    await waitFor(() => expect(calls.find((c) => c.action === 'remove')).toMatchObject({ share_id: '20' }));
    expect(await within(panel).findByText('Only you so far.')).toBeInTheDocument();
  });

  it('says so when there is no one to share with', async () => {
    const user = userEvent.setup();
    serveSharing([], [], []);
    renderWithProviders(<Notes />);

    const panel = await openSharing(user);
    expect(await within(panel).findByText('No one else on this Nextcloud to share with.')).toBeInTheDocument();
  });

  it('shows Nextcloud\'s reason when sharing cannot be listed', async () => {
    const user = userEvent.setup();
    server.use(
      http.post('/api/communication/notes/share', () =>
        HttpResponse.json({ status: 'FAILURE', message: 'Sharing is disabled for this user' }),
      ),
    );
    renderWithProviders(<Notes />);

    const panel = await openSharing(user);
    const alerts = await within(panel).findAllByRole('alert');
    expect(alerts[0]).toHaveTextContent('Sharing is disabled for this user');
  });

  it('renames a note and then shares it using the new path', async () => {
    const user = userEvent.setup();
    const calls: ShareCall[] = [];
    const deletes: Array<{ path?: string }> = [];
    serveSharing(calls, [{ id: 'household', name: 'Household' }], []);
    server.use(
      http.post('/api/communication/notes/write', async ({ request }) => {
        const body = (await request.json()) as { title?: string; path?: string };
        if (body.title === 'Summer trip') {
          return HttpResponse.json({ status: 'SUCCESS', message: 'saved', detail: { path: 'Notes/Summer trip.md' } });
        }
        return HttpResponse.json({ status: 'SUCCESS', message: 'saved', detail: { path: 'Notes/Trip ideas.md' } });
      }),
      http.post('/api/communication/notes/delete', async ({ request }) => {
        deletes.push((await request.json()) as { path?: string });
        return HttpResponse.json({ status: 'SUCCESS', message: 'deleted' });
      }),
    );
    renderWithProviders(<Notes />);

    await user.click(await screen.findByText('Trip ideas'));
    await screen.findByLabelText('Note content');
    const title = await screen.findByLabelText('Note title');
    await user.clear(title);
    await user.type(title, 'Summer trip');
    // Wait for the title to be reflected in the component state
    await waitFor(() => expect(title).toHaveValue('Summer trip'));
    // Click Share immediately after changing the title (before autosave)
    await user.click(screen.getByRole('button', { name: 'Share' }));

    const panel = await screen.findByTestId('note-share');
    expect(await within(panel).findByText('Only you so far.')).toBeInTheDocument();
    await user.selectOptions(await within(panel).findByLabelText('Share with'), 'household');
    await user.click(within(panel).getByRole('button', { name: 'Share' }));

    await waitFor(() =>
      expect(calls.find((c) => c.action === 'add')).toMatchObject({
        path: 'Notes/Summer trip.md',
        share_with: 'household',
      }),
    );
    // The old path must never be used
    expect(calls.find((c) => c.path === 'Notes/Trip ideas.md')).toBeUndefined();
    // The old file should have been deleted by the rename
    await waitFor(() => expect(deletes).toEqual([expect.objectContaining({ path: 'Notes/Trip ideas.md' })]));
  });

  it('creates a new note, waits for autosave, then shares it using the saved path', async () => {
    const user = userEvent.setup();
    const calls: ShareCall[] = [];
    serveSharing(calls, [{ id: 'household', name: 'Household' }], []);
    renderWithProviders(<Notes />);

    await user.click(await screen.findByTestId('quick-capture'));
    const title = await screen.findByLabelText('Note title');
    await user.type(title, 'New note title');
    const content = screen.getByLabelText('Note content');
    await user.type(content, 'New note body');
    // Trigger autosave by waiting
    await waitFor(() => expect(screen.getByTestId('note-save-status')).toHaveTextContent('Saved'), { timeout: 5000 });
    // Share button should now be visible
    await user.click(screen.getByRole('button', { name: 'Share' }));

    const panel = await screen.findByTestId('note-share');
    expect(await within(panel).findByText('Only you so far.')).toBeInTheDocument();
    await user.selectOptions(await within(panel).findByLabelText('Share with'), 'household');
    await user.click(within(panel).getByRole('button', { name: 'Share' }));

    await waitFor(() =>
      expect(calls.find((c) => c.action === 'add')).toMatchObject({
        share_with: 'household',
      }),
    );
    // Path should be the newly created note's path
    const addCall = calls.find((c) => c.action === 'add');
    expect(addCall).toBeDefined();
    expect(addCall?.path).toMatch(/^Notes\/New note title\.md$/);
  });

  it('renames a note and then uses History with the updated path', async () => {
    const user = userEvent.setup();
    const historyCalls: Array<{ path?: string; action?: string }> = [];
    server.use(
      http.post('/api/communication/notes/write', async ({ request }) => {
        const body = (await request.json()) as { title?: string; path?: string };
        if (body.title === 'Summer trip') {
          return HttpResponse.json({ status: 'SUCCESS', message: 'saved', detail: { path: 'Notes/Summer trip.md' } });
        }
        return HttpResponse.json({ status: 'SUCCESS', message: 'saved', detail: { path: 'Notes/Trip ideas.md' } });
      }),
      http.post('/api/communication/notes/delete', async () => {
        return HttpResponse.json({ status: 'SUCCESS', message: 'deleted' });
      }),
      http.post('/api/communication/notes/versions', async ({ request }) => {
        historyCalls.push((await request.json()) as { path?: string; action?: string });
        return HttpResponse.json({ status: 'SUCCESS', message: 'ok', detail: { versions: [] } });
      }),
    );
    renderWithProviders(<Notes />);

    await user.click(await screen.findByText('Trip ideas'));
    await screen.findByLabelText('Note content');
    const title = await screen.findByLabelText('Note title');
    await user.clear(title);
    await user.type(title, 'Summer trip');
    // Wait for the title to be reflected in the component state
    await waitFor(() => expect(title).toHaveValue('Summer trip'));
    // Click History immediately after changing the title
    await user.click(screen.getByRole('button', { name: 'History' }));

    const panel = await screen.findByTestId('note-history');
    expect(panel).toBeInTheDocument();
    await waitFor(() =>
      expect(historyCalls.find((c) => c.action === 'list')).toMatchObject({ path: 'Notes/Summer trip.md' }),
    );
    // The old path must never be used
    expect(historyCalls.find((c) => c.path === 'Notes/Trip ideas.md')).toBeUndefined();
  });
});
