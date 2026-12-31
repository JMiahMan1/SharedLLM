import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import Family from '../pages/Family';
import { renderWithProviders } from './render';
import { server } from './setup';

// The signed-in fixture user's Nextcloud id is "default".
const JARVIS_ENVELOPE = '\n\n```jarvis-envelope\n{"kind": "assistant", "title": "Jarvis"}\n```jarvis-envelope';

const room = {
  id: 9,
  token: 'room-home',
  display_name: 'Home',
  type: 2,
  unread_messages: 1,
  last_read: 201,
  last_common_read: 200,
  last_message: '{file}',
  last_message_actor: 'Sam',
  last_message_actor_id: 'sam',
  last_message_timestamp: 1715000300,
};

const messages = [
  { id: 203, actor_id: 'sam', actor_display_name: 'Sam', timestamp: 1715000400, message_type: 'comment', message: 'Listen to this',
    parameters: { file: { type: 'file', id: '301', name: 'lake.wav', mimetype: 'audio/wav', size: '4355674', path: 'Talk/lake.wav', 'preview-available': 'no' } } },
  { id: 202, actor_id: 'sam', actor_display_name: 'Sam', timestamp: 1715000300, message_type: 'comment', message: '{file}',
    parameters: { file: { type: 'file', id: '300', name: 'pancakes.jpg', mimetype: 'image/jpeg', path: 'Talk/pancakes.jpg', 'preview-available': 'yes' } } },
  { id: 201, actor_id: 'default', actor_display_name: 'Shared/Default User', timestamp: 1715000200, message_type: 'comment',
    message: `Pancakes at 8, and bring syrup.${JARVIS_ENVELOPE}`, parent: { id: 200, actor_display_name: 'Shared/Default User', message: '@Jarvis breakfast?' } },
  { id: 200, actor_id: 'default', actor_display_name: 'Shared/Default User', timestamp: 1715000100, message_type: 'comment', message: '@Jarvis breakfast?' },
];

/** The thread remounts per conversation, so wait for the loaded room's feed. */
async function loadedFeed(): Promise<HTMLElement> {
  return waitFor(() => {
    const feed = screen.getByTestId('chat-feed');
    expect(feed).toHaveTextContent('Pancakes');
    return feed;
  });
}

describe('family chat features', () => {
  let sent: Array<Record<string, unknown>>;
  let edits: Array<Record<string, unknown>>;
  let files: Array<Record<string, unknown>>;
  let games: Array<Record<string, unknown>>;

  beforeEach(() => {
    sent = [];
    edits = [];
    files = [];
    games = [];
    if (!URL.createObjectURL) Object.defineProperty(URL, 'createObjectURL', { value: () => 'blob:mock', writable: true });
    server.use(
      http.get('/api/communication/talk/conversations', () =>
        HttpResponse.json({ status: 'SUCCESS', detail: { conversations: [room] } }),
      ),
      // Talk returns history newest first; the feed must still read top to bottom.
      http.get('/api/communication/talk/messages', () => HttpResponse.json({ status: 'SUCCESS', detail: { messages } })),
      http.get('/api/communication/talk/polls', () => HttpResponse.json({ status: 'SUCCESS', detail: { polls: [] } })),
      http.post('/api/communication/talk/read', () => HttpResponse.json({ status: 'SUCCESS' })),
      http.get('/api/communication/talk/file', () =>
        new HttpResponse(new Uint8Array([0xff, 0xd8, 0xff]), { headers: { 'Content-Type': 'image/jpeg' } }),
      ),
      http.get('/api/communication/talk/mentions', () =>
        HttpResponse.json({ status: 'SUCCESS', detail: { mentions: [{ id: 'sam', label: 'Sam', mention_id: 'sam' }] } }),
      ),
      http.post('/api/communication/talk/messages', async ({ request }) => {
        sent.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ status: 'SUCCESS', detail: { message_record: { id: 999 } } });
      }),
      http.post('/api/communication/talk/messages/edit', async ({ request }) => {
        edits.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ status: 'SUCCESS' });
      }),
      http.post('/api/communication/talk/file', async ({ request }) => {
        files.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ status: 'SUCCESS' });
      }),
      http.post('/api/communication/talk/game', async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        games.push(body);
        return HttpResponse.json({ status: 'SUCCESS', detail: { ...body, started: true } });
      }),
    );
  });

  it('draws a Jarvis answer as Jarvis, quoting the question, with no envelope showing', async () => {
    renderWithProviders(<Family />);
    const feed = await loadedFeed();
    expect(feed).toHaveTextContent('Pancakes at 8, and bring syrup.');
    expect(within(feed).getByText('Jarvis')).toBeInTheDocument();
    expect(within(feed).getByText('AI')).toBeInTheDocument();
    expect(feed).not.toHaveTextContent('jarvis-envelope');
    expect(feed).not.toHaveTextContent('"kind"');
  });

  it('shows "Read" under your latest message once everyone has read it', async () => {
    renderWithProviders(<Family />);
    expect(await screen.findByTestId('receipt')).toHaveTextContent('Read');
  });

  it('shows a recording that was sent with a caption', async () => {
    renderWithProviders(<Family />);
    const feed = await loadedFeed();
    expect(await within(feed).findByRole('button', { name: 'Play lake.wav' })).toBeInTheDocument();
    expect(feed).toHaveTextContent('Listen to this');
  });

  it('shows a shared photo instead of the "{file}" placeholder', async () => {
    renderWithProviders(<Family />);
    const feed = await loadedFeed();
    expect(await within(feed).findByRole('button', { name: /open photo pancakes\.jpg/i })).toBeInTheDocument();
    expect(feed).not.toHaveTextContent('{file}');
  });

  it('marks where you left off with a "New messages" line', async () => {
    renderWithProviders(<Family />);
    expect(await screen.findByTestId('unread-divider')).toHaveTextContent(/new messages/i);
  });

  it('offers Jarvis first when you type @ and moves it to the front', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Family />);
    const input = await screen.findByLabelText('Message');
    await user.type(input, 'what about lunch @ja');
    const option = await screen.findByRole('option', { name: /jarvis/i });
    await user.click(option);
    expect(input).toHaveValue('@Jarvis what about lunch');
  });

  it('shows Jarvis thinking after you ask it something', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Family />);
    const input = await screen.findByLabelText('Message');
    await user.type(input, '@Jarvis what is for dinner?');
    await user.click(screen.getByRole('button', { name: /ask jarvis/i }));
    expect(await screen.findByTestId('jarvis-thinking')).toBeInTheDocument();
    expect(sent[0]?.message).toBe('@Jarvis what is for dinner?');
  });

  it('edits your own message in place', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Family />);
    const feed = await loadedFeed();
    const bubble = within(feed).getAllByTitle('Tap to react').find((el) => el.textContent === '@Jarvis breakfast?');
    await user.click(bubble as HTMLElement);
    await user.click(within(await screen.findByTestId('reaction-bar')).getByRole('button', { name: 'Edit' }));
    const input = screen.getByLabelText('Message');
    expect(input).toHaveValue('@Jarvis breakfast?');
    await user.clear(input);
    await user.type(input, '@Jarvis brunch?');
    await user.click(screen.getByRole('button', { name: /save edit/i }));
    await waitFor(() => expect(edits[0]).toMatchObject({ token: 'room-home', message_id: 200, message: '@Jarvis brunch?' }));
  });

  it('stages a photo and sends it with a caption', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Family />);
    await loadedFeed();
    const photo = new File([new Uint8Array([1, 2, 3])], 'dog.png', { type: 'image/png' });
    await user.upload(screen.getByLabelText('Attach files'), photo);
    expect(await screen.findByTestId('attachment-tray')).toBeInTheDocument();
    await user.type(screen.getByLabelText('Message'), 'Look!');
    await user.click(screen.getByRole('button', { name: /send message/i }));
    await waitFor(() => expect(files[0]).toMatchObject({ token: 'room-home', file_name: 'dog.png', mime_type: 'image/png', caption: 'Look!' }));
    expect(String(files[0].file_base64)).toBe('AQID');
  });

  it('never posts the Jarvis envelope into a quoted reply', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    renderWithProviders(<Family />);
    const feed = await loadedFeed();
    expect(feed.textContent?.match(/@Jarvis breakfast\?/g)?.length).toBe(2); // the message and its quote
  });

  it('starts a story from the chat composer', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Family />);
    await loadedFeed();
    await user.click(screen.getByRole('button', { name: 'Story' }));
    await waitFor(() => expect(games.length).toBe(1));
    expect(games[0]).toMatchObject({ game_command: 'start', game_kind: 'story', token: 'room-home' });
  });
});

describe('opening a conversation', () => {
  it('lands on the latest message once the messages arrive', async () => {
    const original = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'scrollHeight');
    Object.defineProperty(HTMLElement.prototype, 'scrollHeight', { configurable: true, get: () => 5000 });
    try {
      server.use(
        http.get('/api/communication/talk/conversations', () =>
          HttpResponse.json({ status: 'SUCCESS', detail: { conversations: [{ ...room, unread_messages: 0 }] } }),
        ),
        http.get('/api/communication/talk/messages', () => HttpResponse.json({ status: 'SUCCESS', detail: { messages } })),
        http.get('/api/communication/talk/polls', () => HttpResponse.json({ status: 'SUCCESS', detail: { polls: [] } })),
      );
      renderWithProviders(<Family />);
      const feed = await loadedFeed();
      await waitFor(() => expect(feed.scrollTop).toBe(5000));
    } finally {
      if (original) Object.defineProperty(HTMLElement.prototype, 'scrollHeight', original);
      else delete (HTMLElement.prototype as unknown as Record<string, unknown>).scrollHeight;
    }
  });

  it('shows earlier messages on request, keeping the window on every refresh', async () => {
    const user = userEvent.setup();
    const limits: number[] = [];
    const history = (n: number) =>
      Array.from({ length: n }, (_, i) => ({
        id: 1000 - i, actor_id: 'sam', actor_display_name: 'Sam', timestamp: 1715000000 - i * 60,
        message_type: 'comment', message: `message ${1000 - i}`,
      }));
    server.use(
      http.get('/api/communication/talk/messages', ({ request }) => {
        const limit = Number(new URL(request.url).searchParams.get('limit'));
        limits.push(limit);
        // 70 messages in all: the first page is full, the second is not.
        return HttpResponse.json({ status: 'SUCCESS', detail: { messages: history(Math.min(limit, 70)), has_more: limit < 70 } });
      }),
    );
    renderWithProviders(<Family />);

    await user.click(await screen.findByRole('button', { name: /show earlier messages/i }));
    await waitFor(() => expect(screen.getByTestId('chat-feed')).toHaveTextContent('message 931'));
    expect(limits).toContain(100);
    // Everything is loaded now: no more "earlier" to show.
    expect(screen.queryByRole('button', { name: /show earlier messages/i })).not.toBeInTheDocument();
  });

  it('offers earlier messages when the server says there are more, even on a page thinned by reactions', async () => {
    const user = userEvent.setup();
    const history = (n: number) =>
      Array.from({ length: n }, (_, i) => ({
        id: 1000 - i, actor_id: 'sam', actor_display_name: 'Sam', timestamp: 1715000000 - i * 60,
        message_type: 'comment', message: `message ${1000 - i}`,
      }));
    server.use(
      http.get('/api/communication/talk/messages', ({ request }) => {
        const limit = Number(new URL(request.url).searchParams.get('limit'));
        // A page of 50 of which three were reactions: 47 to draw, and the server still says there is more.
        return HttpResponse.json({
          status: 'SUCCESS',
          detail: limit === 50 ? { messages: history(47), has_more: true } : { messages: history(80), has_more: false },
        });
      }),
    );
    renderWithProviders(<Family />);

    await user.click(await screen.findByRole('button', { name: /show earlier messages/i }));
    await waitFor(() => expect(screen.getByTestId('chat-feed')).toHaveTextContent('message 921'));
    expect(screen.queryByRole('button', { name: /show earlier messages/i })).not.toBeInTheDocument();
  });

  it('a short page the server calls complete offers nothing, and a refresh of it is not "loading earlier"', async () => {
    let calls = 0;
    let release: () => void = () => undefined;
    const short = Array.from({ length: 10 }, (_, i) => ({
      id: 500 - i, actor_id: 'sam', actor_display_name: 'Sam', timestamp: 1715000000 - i * 60,
      message_type: 'comment', message: `short ${500 - i}`,
    }));
    server.use(
      http.get('/api/communication/talk/messages', async () => {
        calls += 1;
        // The refresh (a long poll's news) is held open, to look at the screen while it is out.
        if (calls > 1) await new Promise<void>((resolve) => { release = resolve; });
        return HttpResponse.json({ status: 'SUCCESS', detail: { messages: short, has_more: false } });
      }),
    );
    const { queryClient } = renderWithProviders(<Family />);
    await waitFor(() => expect(screen.getByTestId('chat-feed')).toHaveTextContent('short 491'));
    expect(screen.queryByRole('button', { name: /show earlier messages/i })).not.toBeInTheDocument();

    void queryClient.invalidateQueries({ queryKey: ['talk-messages'] });
    await waitFor(() => expect(calls).toBe(2));
    expect(screen.queryByRole('button', { name: /loading/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /show earlier messages/i })).not.toBeInTheDocument();
    release();
  });
});

describe('family chat optimistic send', () => {
  beforeEach(() => {
    server.use(
      http.get('/api/communication/talk/conversations', () =>
        HttpResponse.json({ status: 'SUCCESS', detail: { conversations: [room] } }),
      ),
      http.get('/api/communication/talk/messages', () =>
        HttpResponse.json({ status: 'SUCCESS', detail: { messages } }),
      ),
      http.get('/api/communication/talk/polls', () =>
        HttpResponse.json({ status: 'SUCCESS', detail: { polls: [] } }),
      ),
      http.post('/api/communication/talk/read', () => HttpResponse.json({ status: 'SUCCESS' })),
      http.get('/api/communication/talk/mentions', () =>
        HttpResponse.json({ status: 'SUCCESS', detail: { mentions: [] } }),
      ),
      http.post('/api/communication/talk/messages', () =>
        HttpResponse.json({ status: 'SUCCESS', detail: { message_record: { id: 999 } } }),
      ),
    );
  });

  it('keeps the sent message on screen while the room has not echoed it yet', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Family />);
    const feed = await loadedFeed();

    await user.type(screen.getByLabelText('Message'), 'Bring the good syrup');
    await user.click(screen.getByRole('button', { name: /send message/i }));

    // The room's history above never contains this message, so a bubble dropped
    // as soon as the request succeeded used to blink out of the feed and only
    // come back on a later poll.
    await waitFor(() => expect(screen.getByLabelText('Message')).toHaveValue(''));
    await waitFor(() => expect(feed).toHaveTextContent('Bring the good syrup'));
  });
  it('shows a photo in the feed while it is still uploading', async () => {
    const user = userEvent.setup();
    // Hold the upload open, so the bubble has to exist before the send returns.
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.post('/api/communication/talk/file', async () => {
        await gate;
        return HttpResponse.json({ status: 'SUCCESS', detail: { message_record: { id: 1001 } } });
      }),
    );
    renderWithProviders(<Family />);
    const feed = await loadedFeed();

    await user.upload(
      screen.getByLabelText('Attach files'),
      new File(['x'], 'beach.jpg', { type: 'image/jpeg' }),
    );
    await user.click(screen.getByRole('button', { name: /send message/i }));

    // A photo used to appear only once the upload returned and the thread
    // refetched, so a large one looked like nothing had happened.
    await waitFor(() => expect(feed).toHaveTextContent('beach.jpg'));
    release();
  });
});

