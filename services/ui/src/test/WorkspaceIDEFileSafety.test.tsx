import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import WorkspaceIDE from '../components/workspace/WorkspaceIDE';
import type { Workspace } from '../types/api';
import { renderWithProviders } from './render';
import { server } from './setup';

// A plain textarea keeps the IDE's source editor drivable in happy-dom.
vi.mock('@uiw/react-codemirror', () => ({
  default: ({
    value,
    onChange,
    readOnly,
  }: {
    value: string;
    onChange?: (value: string) => void;
    readOnly?: boolean;
  }) => (
    <textarea
      aria-label="code editor"
      value={value}
      readOnly={readOnly}
      onChange={(event) => onChange?.(event.target.value)}
    />
  ),
}));
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock('react-hot-toast', () => ({
  default: toastMock,
  toast: toastMock,
  Toaster: () => null,
}));

import toast from 'react-hot-toast';

const workspace: Workspace = {
  id: 'ws-1',
  display_name: 'Test Workspace',
  local_path: '/tmp/ws-1',
  sync_mode: 'git',
  scope: 'isolated',
  capabilities: [],
  auto_pull_enabled: false,
};

interface Entry {
  name: string;
  path: string;
  is_dir: boolean;
  size: number;
  mtime?: string;
}

interface ReadBody {
  relative_path?: string;
  max_bytes?: number;
}

interface WriteBody {
  relative_path?: string;
  content?: string;
  expected_sha256?: string;
}

const fileEntry = (path: string, size = 5): Entry => ({
  name: path.split('/').pop() ?? path,
  path,
  is_dir: false,
  size,
  mtime: '2026-11-20T10:00:00Z',
});
const folderEntry = (path: string): Entry => ({ name: path, path, is_dir: true, size: 0 });

function installHandlers(options: {
  entries: (path: string) => Entry[];
  read?: (body: ReadBody) => Record<string, unknown>;
  write?: (body: WriteBody) => Response;
}) {
  const reads: ReadBody[] = [];
  const writes: WriteBody[] = [];
  server.use(
    http.post('/api/workspaces/files/list', async ({ request }) => {
      const body = (await request.json()) as { relative_path?: string };
      const path = body.relative_path ?? '.';
      return HttpResponse.json({ status: 'SUCCESS', relative_path: path, entries: options.entries(path), truncated: false });
    }),
    http.post('/api/workspaces/files/read', async ({ request }) => {
      const body = (await request.json()) as ReadBody;
      reads.push(body);
      return HttpResponse.json(
        options.read?.(body) ?? {
          status: 'SUCCESS',
          relative_path: body.relative_path ?? '',
          content: 'hello',
          truncated: false,
          size: 5,
          sha256: 'base-sha',
        },
      );
    }),
    http.post('/api/workspaces/files/write', async ({ request }) => {
      const body = (await request.json()) as WriteBody;
      writes.push(body);
      return options.write?.(body) ?? HttpResponse.json({ status: 'SUCCESS', sha256: 'fresh-sha' });
    }),
    http.post('/api/workspaces/files/move', () => HttpResponse.json({ status: 'SUCCESS' })),
    http.post('/api/workspaces/files/delete', () => HttpResponse.json({ status: 'SUCCESS' })),
    http.post('/api/workspaces/files/raw', () => new HttpResponse(new Blob(['whole file']))),
    http.get('/api/workspaces/:id/raven/missions', () => HttpResponse.json([])),
    http.get('/api/workspaces/:id/chats', () => HttpResponse.json({ chats: [] })),
    // Opening tabs triggers a debounced session save; keep it from becoming an
    // unhandled MSW request that bleeds an API error into the next test.
    http.put('/api/workspaces/sessions/:id', () => HttpResponse.json({ status: 'SUCCESS' })),
  );
  return { reads, writes };
}

const renderIDE = () => renderWithProviders(<WorkspaceIDE workspace={workspace} onClose={() => {}} />);

const realMatchMedia = window.matchMedia;
// happy-dom answers phone queries with true, which hides the desktop tab strip
// these tests need. Force the desktop layout the same way the phone tests
// force theirs.
beforeAll(() => {
  window.matchMedia = ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: () => {},
    removeEventListener: () => {},
    addListener: () => {},
    removeListener: () => {},
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
});
afterAll(() => {
  window.matchMedia = realMatchMedia;
});

/** Fill in the name the app asks for. */
async function answerName(name: string) {
  const field = await screen.findByLabelText(/name/i, { selector: 'dialog input, [role="dialog"] input' });
  fireEvent.change(field, { target: { value: name } });
  fireEvent.submit(field.closest('form') as HTMLFormElement);
}

beforeEach(() => {
  vi.clearAllMocks();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('workspace IDE file safety', () => {
  it('shows a truncated file as read-only and never writes the cut buffer', async () => {
    const { reads, writes } = installHandlers({
      entries: () => [fileEntry('big.txt', 250000)],
      read: () => ({
        status: 'SUCCESS',
        relative_path: 'big.txt',
        content: 'first 200 KB',
        truncated: true,
        size: 250000,
        sha256: null,
      }),
    });

    renderIDE();
    fireEvent.click(await screen.findByText('big.txt'));

    const banner = await screen.findByTestId('ws-truncated-banner');
    expect(banner).toHaveTextContent(/Showing the first 200 KB of .*read-only\./);
    expect(within(banner).getByRole('button', { name: 'Download full file' })).toBeInTheDocument();
    expect(reads[0]?.max_bytes).toBe(200000);

    const saveButtons = screen.getAllByTitle('Save (Ctrl+S)');
    expect(saveButtons.length).toBeGreaterThan(0);
    saveButtons.forEach((button) => expect(button).toBeDisabled());

    fireEvent.keyDown(window, { key: 's', ctrlKey: true });
    expect(writes).toHaveLength(0);
  });

  it('sends the base hash on save and shows the conflict dialog on a 409', async () => {
    const { writes } = installHandlers({
      entries: () => [fileEntry('notes.txt')],
      read: () => ({
        status: 'SUCCESS',
        relative_path: 'notes.txt',
        content: 'hello',
        truncated: false,
        size: 5,
        sha256: 'base-sha',
      }),
      write: () => HttpResponse.json({ detail: 'changed on disk' }, { status: 409 }),
    });

    renderIDE();
    fireEvent.click(await screen.findByText('notes.txt'));
    fireEvent.change(await screen.findByLabelText('code editor'), { target: { value: 'hello world' } });
    fireEvent.click(screen.getByTitle('Save (Ctrl+S)'));

    const dialog = await screen.findByRole('dialog', { name: 'This file changed since you opened it' });
    expect(writes).toHaveLength(1);
    expect(writes[0]).toMatchObject({ relative_path: 'notes.txt', expected_sha256: 'base-sha' });
    expect(within(dialog).getByRole('button', { name: 'Reload' })).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Overwrite' })).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeInTheDocument();
  });

  it('creates a new file with the must-not-exist sentinel and leaves an existing file alone', async () => {
    const { writes } = installHandlers({
      entries: () => [fileEntry('notes.txt')],
      write: () => HttpResponse.json({ detail: 'already exists' }, { status: 409 }),
    });

    renderIDE();
    fireEvent.click(screen.getByTitle('New file'));
    await answerName('notes.txt');

    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith('A file named notes.txt already exists'),
    );
    expect(writes).toHaveLength(1);
    expect(writes[0]).toMatchObject({ relative_path: 'notes.txt', content: '', expected_sha256: 'new' });
  });

  it('re-keys an open tab when its folder is renamed', async () => {
    installHandlers({
      entries: (path) => (path === '.' ? [folderEntry('src')] : [fileEntry('src/main.ts')]),
    });

    renderIDE();
    fireEvent.click(await screen.findByText('src'));
    fireEvent.click(await screen.findByText('main.ts'));
    expect((await screen.findAllByTitle('src/main.ts')).length).toBeGreaterThan(0);

    // The folder row is replaced by its contents once we navigate into it.
    fireEvent.click(screen.getByLabelText('Workspace root'));
    expect(await screen.findByText('src')).toBeInTheDocument();

    fireEvent.contextMenu(screen.getAllByTitle('src')[0]);
    fireEvent.click(screen.getByText('Rename'));
    await answerName('lib');

    expect((await screen.findAllByTitle('lib/main.ts')).length).toBeGreaterThan(0);
    expect(screen.queryAllByTitle('src/main.ts')).toHaveLength(0);
  });

  it('closes an open child tab when its folder is deleted', async () => {
    installHandlers({
      entries: (path) => (path === '.' ? [folderEntry('src')] : [fileEntry('src/main.ts')]),
    });

    renderIDE();
    fireEvent.click(await screen.findByText('src'));
    fireEvent.click(await screen.findByText('main.ts'));
    expect((await screen.findAllByTitle('src/main.ts')).length).toBeGreaterThan(0);

    // The folder row is replaced by its contents once we navigate into it.
    fireEvent.click(screen.getByLabelText('Workspace root'));
    expect(await screen.findByText('src')).toBeInTheDocument();

    fireEvent.contextMenu(screen.getAllByTitle('src')[0]);
    fireEvent.click(screen.getByText('Delete'));
    const dialog = await screen.findByRole('dialog', { name: 'Delete this file?' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(screen.queryAllByTitle('src/main.ts')).toHaveLength(0));
  });

  it('keeps rich typing in the source buffer when switching views', async () => {
    installHandlers({
      entries: () => [fileEntry('notes.md', 7)],
      read: () => ({
        status: 'SUCCESS',
        relative_path: 'notes.md',
        content: '# Hello',
        truncated: false,
        size: 7,
        sha256: 'base-sha',
      }),
    });

    const { container } = renderIDE();
    fireEvent.click(await screen.findByText('notes.md'));
    fireEvent.click(await screen.findByTitle('Switch to rich markdown editor'));

    const rich = await waitFor(() => {
      const element = container.querySelector('[contenteditable="true"]');
      expect(element).not.toBeNull();
      return element as HTMLDivElement;
    });
    rich.appendChild(document.createTextNode(' typed in rich'));
    fireEvent.input(rich);

    fireEvent.click(screen.getByTitle('Switch to source view'));
    await waitFor(() =>
      expect((screen.getByLabelText('code editor') as HTMLTextAreaElement).value).toContain('typed in rich'),
    );
  });

  it('disables rich editing when the file has a markdown table', async () => {
    installHandlers({
      entries: () => [fileEntry('table.md', 30)],
      read: () => ({
        status: 'SUCCESS',
        relative_path: 'table.md',
        content: '| a | b |\n|---|---|\n| 1 | 2 |',
        truncated: false,
        size: 30,
        sha256: 'base-sha',
      }),
    });

    renderIDE();
    fireEvent.click(await screen.findByText('table.md'));

    const richButton = await screen.findByTitle('Rich editing would lose tables/footnotes in this file');
    expect(richButton).toBeDisabled();
  });
});
