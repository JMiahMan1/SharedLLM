import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import Notes from '../pages/Notes';
import { EMPTY_NOTES_INDEX, NOTE_COLOR_BG, readNotesSnapshot, writeNotesSnapshot } from '../lib/notesMeta';
import { renderWithProviders } from './render';
import { confirmDialog } from '../components/ui/confirmDialog';

// Destructive actions draw the app's own dialog now, not the browser's.
vi.mock('../components/ui/confirmDialog', () => ({ confirmDialog: vi.fn(async () => true) }));
const confirmMock = vi.mocked(confirmDialog);
import {
  notesCheckOffCalls,
  notesDuplicateCalls,
  notesEmptyTrashCalls,
  notesFixtures,
  notesIndexNow,
  notesMetaWrites,
  notesMoveCalls,
  notesReadCalls,
  notesWriteCalls,
  server,
} from './setup';
import { http, HttpResponse } from 'msw';
import toast, { Toaster } from 'react-hot-toast';

const lastIndex = (path: string) => {
  const meta = notesMetaWrites.at(-1)?.meta as
    | { notes?: Record<string, { previousPath?: string; color?: string }> }
    | undefined;
  return meta?.notes?.[path];
};

describe('Notes (Keep-style)', () => {
  beforeEach(() => {
    localStorage.clear();
    toast.remove();
  });

  it('lists notes with content previews and checklists', async () => {
    renderWithProviders(<Notes />);

    expect(await screen.findByText('Shared Checklist')).toBeInTheDocument();
    expect(await screen.findByText('Trip ideas')).toBeInTheDocument();

    // checklist item parsed from the note body renders as a real checkbox
    expect(await screen.findByText('Pick up groceries')).toBeInTheDocument();
  });

  it('saves with a full write, never append', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await user.click(await screen.findByTestId('quick-capture'));
    await user.type(screen.getByLabelText('Note title'), 'Grocery run');
    await user.type(screen.getByLabelText('Note content'), 'milk and eggs');
    await user.click(screen.getByRole('button', { name: /save/i }));

    await waitFor(() => {
      expect(notesWriteCalls.length).toBe(1);
    });
    expect(notesWriteCalls[0].title).toBe('Grocery run');
    expect(notesWriteCalls[0].content).toContain('milk and eggs');
  });

  it('opens a note without its stored header and saves it in place', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await user.click(await screen.findByText('Trip ideas'));
    const content = await screen.findByLabelText('Note content');
    // The server writes "# title / Category:" itself; showing it here put a
    // second copy on top of the note with every save.
    expect(content.textContent).toBe('Sedona in the fall, then the coast.');
    await user.click(screen.getByRole('button', { name: /^save$/i }));

    await waitFor(() => expect(notesWriteCalls.length).toBe(1));
    expect(notesWriteCalls[0]).toMatchObject({ title: 'Trip ideas', path: 'Notes/Trip ideas.md', category: 'Notes' });
  });

  it('a colour picked in the open note tints it at once and is kept for its card', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await user.click(await screen.findByText('Trip ideas'));
    const editor = await screen.findByTestId('note-editor');
    expect(editor).toHaveStyle({ background: NOTE_COLOR_BG.default });

    await user.click(within(editor).getByRole('button', { name: 'Colour Rose' }));
    expect(editor).toHaveStyle({ background: NOTE_COLOR_BG.rose });

    await user.click(screen.getByRole('button', { name: /^save$/i }));
    await waitFor(() => expect(lastIndex('Notes/Trip ideas.md')).toMatchObject({ color: 'rose' }));
    await waitFor(() => expect(screen.queryByTestId('note-editor')).not.toBeInTheDocument());
    const card = screen.getAllByTestId('note-card').find((el) => within(el).queryByText('Trip ideas'));
    expect(card).toHaveStyle({ background: NOTE_COLOR_BG.rose });
  });

  it('renaming a note writes it under the new name and removes the old file', async () => {
    const user = userEvent.setup();
    const deletes: Array<{ path?: string }> = [];
    server.use(
      http.post('/api/communication/notes/write', async ({ request }) => {
        notesWriteCalls.push((await request.json()) as never);
        return HttpResponse.json({ status: 'SUCCESS', message: 'saved', detail: { path: 'Notes/Fall trip.md' } });
      }),
      http.post('/api/communication/notes/delete', async ({ request }) => {
        deletes.push((await request.json()) as { path?: string });
        return HttpResponse.json({ status: 'SUCCESS', message: 'deleted' });
      }),
    );
    renderWithProviders(<Notes />);

    await user.click(await screen.findByText('Trip ideas'));
    const title = await screen.findByLabelText('Note title');
    await user.clear(title);
    await user.type(title, 'Fall trip');
    await user.click(screen.getByRole('button', { name: /^save$/i }));

    await waitFor(() => expect(deletes).toEqual([expect.objectContaining({ path: 'Notes/Trip ideas.md' })]));
    expect(notesWriteCalls[0]).toMatchObject({ title: 'Fall trip' });
    expect((notesWriteCalls[0] as { path?: string }).path).toBeUndefined();
  });

  it('toggles checklist items on the server', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    const checkbox = await screen.findByRole('button', { name: /check pick up groceries/i });
    await user.click(checkbox);

    await waitFor(() => {
      expect(notesCheckOffCalls.length).toBe(1);
    });
    expect(notesCheckOffCalls[0].item).toBe('Pick up groceries');
  });

  it('pins a note into the shared notes index', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getAllByRole('button', { name: /pin note/i })[1]);

    await waitFor(() => {
      const pinned = notesMetaWrites.some(
        (call) => (call.meta as { notes?: Record<string, { pinned?: boolean }> })?.notes?.['Notes/Trip ideas.md']?.pinned,
      );
      expect(pinned).toBe(true);
    });
  });

  it('filters notes by search text', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.type(screen.getByLabelText('Search notes'), 'groceries');

    await waitFor(() => {
      expect(screen.queryByText('Trip ideas')).not.toBeInTheDocument();
    });
    expect(screen.getByText('Shared Checklist')).toBeInTheDocument();
  });

  it('surfaces a failure instead of pretending the list loaded', async () => {
    server.use(
      http.post('/api/communication/notes/list', () =>
        HttpResponse.json({ status: 'FAILURE', message: 'Nextcloud credentials missing.' })
      )
    );
    renderWithProviders(<Notes />);

    await waitFor(() => {
      expect(screen.getByText(/nextcloud credentials missing/i)).toBeInTheDocument();
    });
    // A failed load must not masquerade as "you have no notes"
    expect(screen.queryByText(/no notes yet/i)).not.toBeInTheDocument();
  });

  it('loads every preview with the list instead of one read per note', async () => {
    renderWithProviders(<Notes />);

    expect(await screen.findByText('Pick up groceries')).toBeInTheDocument();
    expect(screen.getByText('Sedona in the fall, then the coast.')).toBeInTheDocument();
    // 24 parallel reads used to fill the server's Nextcloud connections.
    expect(notesReadCalls).toEqual([]);
  });

  it('opens a note from a fresh read, not the preview', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await user.click(await screen.findByText('Trip ideas'));

    await screen.findByLabelText('Note content');
    expect(notesReadCalls).toEqual([expect.objectContaining({ title: 'Trip ideas' })]);
  });

  it('opens the exact note named in the URL from the dashboard widget', async () => {
    renderWithProviders(<Notes />, { route: '/notes?note=Notes%2FTrip%20ideas.md' });

    await waitFor(() => {
      expect(screen.getByLabelText('Note content').textContent).toBe('Sedona in the fall, then the coast.');
    });
    expect(notesReadCalls).toEqual([expect.objectContaining({ path: 'Notes/Trip ideas.md' })]);
  });

  it('starts a new note from the Android widget quick add link', async () => {
    renderWithProviders(<Notes />, { route: '/notes?new=1' });

    const title = await screen.findByLabelText('Note title');
    expect((title as HTMLInputElement).value).toBe('');
    expect(screen.getByLabelText('Note content').textContent).toBe('');
    expect(notesReadCalls).toEqual([]);
  });

  it('does not open an empty editor when the note cannot be read', async () => {
    const user = userEvent.setup();
    server.use(
      http.post('/api/communication/notes/read', () =>
        HttpResponse.json({ status: 'FAILURE', message: 'Note error: TimeoutError' })
      )
    );
    renderWithProviders(<Notes />);

    await user.click(await screen.findByText('Trip ideas'));

    // Saving an empty editor would have overwritten the note.
    await waitFor(() => expect(screen.queryByText(/opening note/i)).not.toBeInTheDocument());
    expect(screen.queryByLabelText('Note content')).not.toBeInTheDocument();
    expect(notesWriteCalls).toEqual([]);
  });

  it('keeps typing inside the editor without re-reading the list', async () => {
    const user = userEvent.setup();
    let lists = 0;
    server.use(
      http.post('/api/communication/notes/list', async ({ request }) => {
        lists += 1;
        const body = (await request.json()) as { previews?: boolean };
        expect(body.previews).toBe(true);
        return HttpResponse.json({ status: 'SUCCESS', message: 'ok', detail: { notes: [], directories: ['Notes'] } });
      })
    );
    renderWithProviders(<Notes />);

    await user.click(await screen.findByTestId('quick-capture'));
    await user.type(screen.getByLabelText('Note content'), 'a few words');

    expect(screen.getByLabelText('Note content').textContent).toBe('a few words');
    expect(lists).toBe(1);
  });

  it('archives a note by moving it into Notes/Archive and keeps its origin', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getByRole('button', { name: 'Archive Trip ideas' }));

    await waitFor(() => expect(notesMoveCalls.length).toBe(1));
    expect(notesMoveCalls[0]).toMatchObject({
      path: 'Notes/Trip ideas.md',
      destination: 'Notes/Archive/Trip ideas.md',
    });
    await waitFor(() => {
      expect(lastIndex('Notes/Archive/Trip ideas.md')?.previousPath).toBe('Notes/Trip ideas.md');
    });
  });

  it('archives several selected notes in one pass', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getByTestId('select-notes'));
    await user.click(screen.getByText('Trip ideas'));
    await user.click(screen.getByText('Shared Checklist'));

    expect(screen.getByTestId('bulk-bar')).toHaveTextContent('2 selected');
    await user.click(within(screen.getByTestId('bulk-bar')).getByRole('button', { name: 'Archive' }));

    await waitFor(() => expect(notesMoveCalls.length).toBe(2));
    expect(notesMoveCalls.map((call) => call.destination).sort()).toEqual([
      'Notes/Archive/Shared Checklist.md',
      'Notes/Archive/Trip ideas.md',
    ]);
    // The server records where each came from; the page reads that back
    // instead of writing a second copy of the index over it.
    const index = notesIndexNow().notes as Record<string, { previousPath?: string }>;
    expect(index['Notes/Archive/Shared Checklist.md']?.previousPath).toBe('Notes/Shared Checklist.md');
    expect(index['Notes/Archive/Trip ideas.md']?.previousPath).toBe('Notes/Trip ideas.md');
    expect(notesMetaWrites).toHaveLength(0);
  });

  it('retries a stalled move once, and a note already gone counts as archived, not an error', async () => {
    const tries: string[] = [];
    server.use(
      http.post('/api/communication/notes/move', async ({ request }) => {
        const body = (await request.json()) as { path: string; destination: string };
        tries.push(body.path);
        // The first answer was lost; the move had happened, so the retry finds nothing.
        if (tries.filter((p) => p === body.path).length === 1) return HttpResponse.json({ detail: 'timeout' }, { status: 504 });
        return HttpResponse.json({ status: 'FAILURE', message: 'Could not move the note (HTTP 404).', service: 'note_move' });
      }),
    );
    const errors = vi.spyOn(toast, 'error');
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <Toaster />
        <Notes />
      </>,
    );

    await screen.findByText('Trip ideas');
    await user.click(screen.getByTestId('select-notes'));
    await user.click(screen.getByText('Trip ideas'));
    await user.click(within(screen.getByTestId('bulk-bar')).getByRole('button', { name: 'Archive' }));

    await waitFor(() => expect(tries).toEqual(['Notes/Trip ideas.md', 'Notes/Trip ideas.md']));
    expect(await screen.findByTestId('undo-toast', {}, { timeout: 3000 })).toHaveTextContent('Archived 1 note');
    expect(errors).not.toHaveBeenCalled();
    errors.mockRestore();
  });

  it('teaches Jarvis just the selected notes, or picks what to learn from the menu', async () => {
    const taught: Array<Record<string, unknown>> = [];
    server.use(
      http.post('/api/communication/notes/sync_rag', async ({ request }) => {
        taught.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ status: 'SUCCESS', message: 'Indexed', service: 'note_sync_rag' });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getByTestId('select-notes'));
    await user.click(screen.getByText('Trip ideas'));
    await user.click(screen.getByText('Shared Checklist'));
    await user.click(screen.getByTestId('bulk-teach'));
    await waitFor(() => expect(taught).toHaveLength(1));
    expect((taught[0].paths as string[]).sort()).toEqual(['Notes/Shared Checklist.md', 'Notes/Trip ideas.md']);

    await user.click(screen.getByTestId('teach-jarvis'));
    await user.click(within(screen.getByTestId('teach-menu')).getByRole('menuitem', { name: 'All notes' }));
    await waitFor(() => expect(taught).toHaveLength(2));
    expect(taught[1].paths).toBeUndefined();
  });

  it('moves a note to Notes/Trash and restores it to where it lived', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getByRole('button', { name: 'Move Trip ideas to trash' }));

    await waitFor(() => expect(notesMoveCalls.length).toBe(1));
    expect(notesMoveCalls[0].destination).toBe('Notes/Trash/Trip ideas.md');

    await user.click(await screen.findByRole('button', { name: /^Trash/ }));
    await user.click(await screen.findByRole('button', { name: 'Restore Trip ideas' }));

    await waitFor(() => expect(notesMoveCalls.length).toBe(2));
    expect(notesMoveCalls[1].destination).toBe('Notes/Trip ideas.md');
  });

  it('moves the card to trash before the server answers', async () => {
    const user = userEvent.setup();
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post('/api/communication/notes/move', async ({ request }) => {
        const body = (await request.json()) as { path?: string };
        await gate;
        // Model the server actually moving the file before it answers.
        const target = notesFixtures.find((n) => n.path === body.path);
        if (target) target.path = 'Notes/Trash/Trip ideas.md';
        return HttpResponse.json({ status: 'SUCCESS', message: 'Moved', service: 'note_move' });
      }),
    );
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getByRole('button', { name: 'Move Trip ideas to trash' }));

    // The card leaves the shelf at once, while the move is still in flight.
    await waitFor(() => expect(screen.queryByText('Trip ideas')).toBeNull());

    release();
    await waitFor(() => expect(screen.queryByText('Trip ideas')).toBeNull());
    await user.click(await screen.findByRole('button', { name: /^Trash/ }));
    expect(await screen.findByRole('button', { name: 'Restore Trip ideas' })).toBeTruthy();
  });

  it('puts the card back when the move is refused', async () => {
    const user = userEvent.setup();
    server.use(
      http.post('/api/communication/notes/move', () =>
        HttpResponse.json({ status: 'FAILURE', message: 'Source is gone' }),
      ),
    );
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getByRole('button', { name: 'Move Trip ideas to trash' }));

    // It leaves optimistically, then the refusal brings it home.
    expect(await screen.findByText('Trip ideas')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Restore Trip ideas' })).toBeNull();
  });

  it('duplicates a note through the copy route', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getByRole('button', { name: 'Duplicate Trip ideas' }));

    await waitFor(() => expect(notesDuplicateCalls.length).toBe(1));
    expect(notesDuplicateCalls[0]).toMatchObject({ path: 'Notes/Trip ideas.md' });
  });

  it('empties the trash after a confirmation', async () => {
    const user = userEvent.setup();
    confirmMock.mockResolvedValue(true);
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getByRole('button', { name: 'Move Trip ideas to trash' }));
    await waitFor(() => expect(notesMoveCalls.length).toBe(1));

    await user.click(await screen.findByRole('button', { name: /^Trash/ }));
    await user.click(await screen.findByRole('button', { name: 'Empty trash' }));

    await waitFor(() => expect(notesEmptyTrashCalls.length).toBe(1));
    vi.unstubAllGlobals();
  });

  it('shows inline #labels and filters the shelf by one', async () => {
    const user = userEvent.setup();
    notesFixtures.push({ title: 'Weekend plans', path: 'Notes/Weekend plans.md', size: 40, modified: '2026-05-11T12:00:00.000Z' });
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    // The card carries its label; the shelf filter carries the same one.
    const cardChip = await screen.findByRole('button', { name: '#outdoors' });
    await user.click(cardChip);

    await waitFor(() => expect(screen.queryByText('Trip ideas')).not.toBeInTheDocument());
    expect(screen.getByText('Weekend plans')).toBeInTheDocument();
  });

  it('understands a tag: search', async () => {
    const user = userEvent.setup();
    notesFixtures.push({ title: 'Weekend plans', path: 'Notes/Weekend plans.md', size: 40, modified: '2026-05-11T12:00:00.000Z' });
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.type(screen.getByLabelText('Search notes'), 'tag:outdoors');

    await waitFor(() => expect(screen.queryByText('Trip ideas')).not.toBeInTheDocument());
    expect(screen.getByText('Weekend plans')).toBeInTheDocument();
  });

  it('adds a #label from the editor', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    await user.click(screen.getByTestId('quick-capture'));
    await user.type(await screen.findByLabelText('Note label'), 'friends');
    await user.click(screen.getByRole('button', { name: 'Add label' }));

    expect(screen.getByLabelText('Note content').textContent).toContain('#friends');
  });

  it('paints the shelf from the last visit before the list answers', () => {
    writeNotesSnapshot(
      'me',
      [
        {
          title: 'Snapshot note',
          path: 'Notes/Snapshot note.md',
          size: 40,
          modified: '2026-05-11T12:00:00.000Z',
          content: '# Snapshot note\nCategory: Notes\n\nCached line',
        },
      ],
      EMPTY_NOTES_INDEX,
    );

    renderWithProviders(<Notes />);

    // The seeded list renders on the first paint, so nothing shows a spinner.
    expect(screen.getByText('Snapshot note')).toBeInTheDocument();
    expect(screen.queryByText('Loading your notes...')).not.toBeInTheDocument();
  });

  it('keeps the list in a snapshot for the next visit', async () => {
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    const snapshot = readNotesSnapshot('me');
    expect(snapshot?.notes).toHaveLength(notesFixtures.length);
    expect(typeof snapshot?.savedAt).toBe('number');
  });

  it('offers Undo after trashing a note and moves it back through the move route', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <Toaster />
        <Notes />
      </>,
    );

    await screen.findByText('Trip ideas');
    await user.click(screen.getByRole('button', { name: 'Move Trip ideas to trash' }));
    const undoToast = await screen.findByTestId('undo-toast');
    expect(undoToast).toHaveTextContent('Moved to trash "Trip ideas"');
    await user.click(within(undoToast).getByRole('button', { name: 'Undo' }));

    await waitFor(() => expect(notesMoveCalls.length).toBe(2));
    expect(notesMoveCalls[0]).toMatchObject({ path: 'Notes/Trip ideas.md', destination: 'Notes/Trash/Trip ideas.md' });
    expect(notesMoveCalls[1]).toMatchObject({ path: 'Notes/Trash/Trip ideas.md', destination: 'Notes/Trip ideas.md' });
    // Back on the shelf, the index no longer points at a trash origin.
    await waitFor(() => expect(lastIndex('Notes/Trip ideas.md')?.previousPath).toBeUndefined());
    expect(await screen.findByText('Trip ideas')).toBeInTheDocument();
  });

  it('undoes a bulk archive by moving each note back where it was', async () => {
    const user = userEvent.setup();
    renderWithProviders(
      <>
        <Toaster />
        <Notes />
      </>,
    );

    await screen.findByText('Trip ideas');
    await user.click(screen.getByTestId('select-notes'));
    await user.click(screen.getByText('Trip ideas'));
    await user.click(screen.getByText('Shared Checklist'));
    await user.click(within(screen.getByTestId('bulk-bar')).getByRole('button', { name: 'Archive' }));

    const undoToast = await screen.findByTestId('undo-toast');
    expect(undoToast).toHaveTextContent('Archived 2 notes');
    await user.click(within(undoToast).getByRole('button', { name: 'Undo' }));

    await waitFor(() => expect(notesMoveCalls.length).toBe(4));
    expect(notesMoveCalls.slice(2).map((c) => [c.path, c.destination]).sort()).toEqual([
      ['Notes/Archive/Shared Checklist.md', 'Notes/Shared Checklist.md'],
      ['Notes/Archive/Trip ideas.md', 'Notes/Trip ideas.md'],
    ]);
  });

  it('withdraws the Undo offer when the move itself fails', async () => {
    const user = userEvent.setup();
    server.use(
      http.post('/api/communication/notes/move', () => HttpResponse.json({ status: 'FAILURE', message: 'Source is gone' })),
    );
    renderWithProviders(
      <>
        <Toaster />
        <Notes />
      </>,
    );

    await screen.findByText('Trip ideas');
    await user.click(screen.getByRole('button', { name: 'Archive Trip ideas' }));

    expect(await screen.findByText('Source is gone')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByTestId('undo-toast')).toBeNull());
  });

  it('switches between grid and list and remembers the choice on this device', async () => {
    const user = userEvent.setup();
    const { unmount } = renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    expect(screen.getByTestId('notes-shelf')).toHaveAttribute('data-layout', 'grid');
    await user.click(screen.getByRole('button', { name: 'Show notes as a list' }));
    expect(screen.getByTestId('notes-shelf')).toHaveAttribute('data-layout', 'list');
    unmount();

    renderWithProviders(<Notes />);
    await screen.findByText('Trip ideas');
    expect(screen.getByTestId('notes-shelf')).toHaveAttribute('data-layout', 'list');
    expect(screen.getByRole('button', { name: 'Show notes as a grid' })).toBeInTheDocument();
  });

  it('opens a note from the list text without a fresh read wait', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notes />);

    await screen.findByText('Trip ideas');
    notesReadCalls.length = 0;
    await user.click(screen.getByText('Trip ideas'));

    // The stored text shows at once, then the read reconciles it.
    expect(await screen.findByText(/Sedona in the fall/, { selector: '[role="textbox"] *' })).toBeInTheDocument();
    await waitFor(() => expect(notesReadCalls.length).toBe(1));
  });
});
