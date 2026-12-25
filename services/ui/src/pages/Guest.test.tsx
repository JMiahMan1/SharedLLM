import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import Guest from './Guest';

/**
 * The guest page (docs/FAMILY_CHAT_PLAN.md, G1-G5): every state it can show,
 * and that the one-time invitation code leaves the address bar at once and is
 * never logged. Names, rooms and messages are made up.
 */

type FakeResponse = { ok: boolean; status: number; json: () => Promise<unknown> };

const respond = (status: number, body: unknown = {}): FakeResponse => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
});

const ROOM = {
  id: 'room-1',
  kind: 'group',
  name: 'The Long Family Group Chat Name',
  people: ['Aunt Very Long Name', 'Uncle Also Very Long Name'],
  newest_at: '2026-12-25T10:00:00',
  unread: false,
};

const MESSAGE = {
  id: 'msg-1',
  sender: 'Aunt Very Long Name',
  household: false,
  mine: false,
  text: 'A long message with a very long unwieldy word: pneumonoultramicroscopic silicovolcanoconiosis.',
  at: '2026-12-25T10:00:00',
  edited: false,
  deleted: false,
  reply_to_id: null,
  files: [],
  reactions: [{ emoji: '❤', count: 1, mine: false }],
};

const ROOMS_BODY = {
  name: 'Guest Person',
  access_until: '2027-01-24T10:00:00',
  rooms: [ROOM],
};

let fetchMock: ReturnType<typeof vi.fn>;

function setUrl(path: string): void {
  window.history.replaceState({}, '', path);
}

function fetchRoutes(routes: Array<{ match: (url: string, init?: RequestInit) => boolean; respond: () => FakeResponse }>): void {
  fetchMock = vi.fn(async (input: unknown, init?: RequestInit) => {
    const url = String(input);
    const method = String(init?.method || 'GET').toUpperCase();
    for (const route of routes) {
      if (route.match(url, init)) return route.respond();
    }
    return respond(404, { detail: `unexpected ${method} ${url}` });
  });
  vi.stubGlobal('fetch', fetchMock);
}

const calls = (): string[] => fetchMock.mock.calls.map(([url]) => String(url));

beforeEach(() => {
  setUrl('/guest');
  // happy-dom does not scroll: the page scrolls the message list into view.
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('the guest page', () => {
  it('asks for a link when opened without an invitation and none is stored', async () => {
    fetchRoutes([{ match: (url) => url.endsWith('/api/guest/rooms'), respond: () => respond(401, { detail: 'Please sign out and try again' }) }]);
    render(<Guest />);
    expect(await screen.findByText('Use your invitation link')).toBeInTheDocument();
    expect(screen.getByText(/open the invitation link the family sent you/i)).toBeInTheDocument();
  });

  it('opens the invitation, scrubs the code from the address bar at once, and never logs it', async () => {
    const token = 'a'.repeat(43);
    setUrl(`/guest?invite=${token}`);
    const logSpy = vi.spyOn(console, 'log').mockImplementation(() => undefined);
    const infoSpy = vi.spyOn(console, 'info').mockImplementation(() => undefined);
    const warnSpy = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    fetchRoutes([
      { match: (url, init) => url.endsWith('/api/guest/accept') && init?.method === 'POST', respond: () => respond(200, { name: 'Guest Person' }) },
      { match: (url) => url.endsWith('/api/guest/rooms'), respond: () => respond(200, ROOMS_BODY) },
      { match: (url) => url.includes('/messages'), respond: () => respond(200, { messages: [MESSAGE] }) },
      { match: (url) => url.endsWith('/read'), respond: () => respond(200, { status: 'ok' }) },
    ]);
    render(<Guest />);
    // The room shows, and the address bar no longer holds the code.
    expect(await screen.findByText('The Long Family Group Chat Name')).toBeInTheDocument();
    expect(window.location.search).toBe('');
    expect(window.location.href).not.toContain(token);
    // The code was sent once, to /accept only.
    const acceptCall = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/api/guest/accept'));
    expect(acceptCall).toBeDefined();
    expect(JSON.parse(String(acceptCall?.[1]?.body))).toEqual({ token });
    // Nothing of the app was asked for: only /api/guest.
    for (const url of calls()) expect(url.startsWith('/api/guest')).toBe(true);
    // The code was never logged.
    for (const spy of [logSpy, infoSpy, warnSpy, errorSpy]) {
      for (const args of spy.mock.calls) expect(JSON.stringify(args)).not.toContain(token);
    }
    // The message from the room, its reaction, and until when access lasts.
    expect(await screen.findByText(/pneumonoultramicroscopic silicovolcanoconiosis/)).toBeInTheDocument();
    expect(await screen.findByText(/❤/)).toBeInTheDocument();
    expect(screen.getByText(/This access lasts until/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Leave' })).toBeInTheDocument();
  });

  it('shows the used-up page when the link was already used or is too old', async () => {
    setUrl('/guest?invite=used-up-link-token-value');
    fetchRoutes([
      { match: (url, init) => url.endsWith('/api/guest/accept') && init?.method === 'POST', respond: () => respond(404, { detail: 'This link was used already or is too old. Please ask for a new one.' }) },
    ]);
    render(<Guest />);
    expect(await screen.findByText('This link cannot be used')).toBeInTheDocument();
    expect(screen.getByText(/already used, or it is too old/i)).toBeInTheDocument();
    expect(window.location.search).toBe('');
  });

  it('shows the taken-back page when the family removed the guest', async () => {
    fetchRoutes([{ match: (url) => url.endsWith('/api/guest/rooms'), respond: () => respond(401, { detail: 'Please ask for a new invitation link' }) }]);
    render(<Guest />);
    expect(await screen.findByText('This invitation is no longer active')).toBeInTheDocument();
    expect(screen.getByText(/taken back/i)).toBeInTheDocument();
  });

  it('shows the paused page when access is paused', async () => {
    fetchRoutes([{ match: (url) => url.endsWith('/api/guest/rooms'), respond: () => respond(403, { detail: 'Your access is paused. Please ask the family.' }) }]);
    render(<Guest />);
    expect(await screen.findByText('Access is paused')).toBeInTheDocument();
  });

  it('shows the too-many-tries page with a way to try again', async () => {
    let roomsCalls = 0;
    fetchRoutes([
      {
        match: (url) => url.endsWith('/api/guest/rooms'),
        respond: () => (++roomsCalls === 1 ? respond(429, { detail: 'That was a lot at once.' }) : respond(200, ROOMS_BODY)),
      },
      { match: (url) => url.includes('/messages'), respond: () => respond(200, { messages: [] }) },
    ]);
    render(<Guest />);
    expect(await screen.findByText('Please wait a moment')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('The Long Family Group Chat Name')).toBeInTheDocument();
  });

  it('shows the no-network page when the chat cannot be reached', async () => {
    fetchMock = vi.fn(async () => { throw new TypeError('Failed to fetch'); });
    vi.stubGlobal('fetch', fetchMock);
    render(<Guest />);
    expect(await screen.findByText('No connection')).toBeInTheDocument();
    expect(screen.getByText(/Check your connection/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(calls().length).toBeGreaterThan(1);
  });

  it('reads and writes messages, and shows the chats it was invited to', async () => {
    // The room keeps what is said in it: what is sent comes back on the next read.
    const inbox = [MESSAGE];
    fetchRoutes([
      { match: (url) => url.endsWith('/api/guest/rooms'), respond: () => respond(200, ROOMS_BODY) },
      { match: (url, init) => url.includes('/messages') && (!init?.method || init.method === 'GET'), respond: () => respond(200, { messages: [...inbox] }) },
      {
        match: (url, init) => url.includes('/messages') && init?.method === 'POST',
        respond: () => {
          const sent = { ...MESSAGE, id: 'msg-2', sender: 'You', mine: true, text: 'Hello from the guest' };
          inbox.push(sent);
          return respond(200, sent);
        },
      },
      { match: (url) => url.endsWith('/read'), respond: () => respond(200, { status: 'ok' }) },
    ]);
    render(<Guest />);
    expect(await screen.findByText('The Long Family Group Chat Name')).toBeInTheDocument();
    const box = screen.getByLabelText('Message');
    await userEvent.type(box, 'Hello from the guest');
    await userEvent.click(screen.getByRole('button', { name: 'Send' }));
    await waitFor(() => expect(screen.getByText('Hello from the guest')).toBeInTheDocument());
    const post = fetchMock.mock.calls.find(([url, init]) => String(url).includes('/messages') && String(init?.method) === 'POST');
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({ body: 'Hello from the guest' });
    expect(box).toHaveValue('');
    // The earlier message is still there: the guest reads from when they joined.
    expect(screen.getByText(/pneumonoultramicroscopic/)).toBeInTheDocument();
  });

  it('leaves only after a question, and says so only when the server signed the guest out', async () => {
    let status = 502;
    fetchRoutes([
      { match: (url) => url.endsWith('/api/guest/rooms'), respond: () => respond(200, ROOMS_BODY) },
      { match: (url) => url.includes('/messages'), respond: () => respond(200, { messages: [] }) },
      { match: (url) => url.endsWith('/sign-out'), respond: () => respond(status, { status: 'ok' }) },
    ]);
    render(<Guest />);
    await screen.findByText('The Long Family Group Chat Name');
    await userEvent.click(screen.getByRole('button', { name: 'Leave' }));
    await userEvent.click(screen.getByRole('button', { name: 'Stay' }));
    expect(calls().some((url) => url.endsWith('/sign-out'))).toBe(false);
    await userEvent.click(screen.getByRole('button', { name: 'Leave' }));
    await userEvent.click(screen.getByRole('button', { name: 'Yes, leave' }));
    expect(await screen.findByText(/You are still signed in/)).toBeInTheDocument();
    status = 200;
    await userEvent.click(screen.getByRole('button', { name: 'Leave' }));
    await userEvent.click(screen.getByRole('button', { name: 'Yes, leave' }));
    expect(await screen.findByText('You have left the chat')).toBeInTheDocument();
  });

  it.each([['the network', 0], ['the server', 502]])('keeps the invitation when %s fails, and nowhere but in memory', async (_name, status) => {
    setUrl('/guest?invite=the-one-time-code');
    let tries = 0;
    fetchRoutes([
      {
        match: (url) => url.endsWith('/accept'),
        respond: () => {
          tries += 1;
          if (tries > 1) return respond(200, { name: 'Guest Person' });
          if (!status) throw new TypeError('Failed to fetch');
          return respond(status);
        },
      },
      { match: (url) => url.endsWith('/api/guest/rooms'), respond: () => respond(200, ROOMS_BODY) },
      { match: (url) => url.includes('/messages'), respond: () => respond(200, { messages: [] }) },
    ]);
    render(<Guest />);
    await screen.findByText('No connection');
    expect(window.location.search).toBe('');
    expect(JSON.stringify({ ...localStorage, ...sessionStorage })).not.toContain('the-one-time-code');
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('The Long Family Group Chat Name')).toBeInTheDocument();
    expect(tries).toBe(2);
  });

  it('shows a friendly empty state when there are no chats yet', async () => {
    fetchRoutes([{ match: (url) => url.endsWith('/api/guest/rooms'), respond: () => respond(200, { name: 'Guest Person', access_until: null, rooms: [] }) }]);
    render(<Guest />);
    expect(await screen.findByText('No chats yet')).toBeInTheDocument();
    expect(screen.getByText(/The family can take back this access at any time/)).toBeInTheDocument();
  });

  it('asks no address outside /api/guest in any state', async () => {
    fetchRoutes([
      { match: (url) => url.endsWith('/api/guest/rooms'), respond: () => respond(200, ROOMS_BODY) },
      { match: (url) => url.includes('/messages'), respond: () => respond(200, { messages: [MESSAGE] }) },
      { match: (url) => url.endsWith('/read'), respond: () => respond(200, { status: 'ok' }) },
    ]);
    render(<Guest />);
    await screen.findByText('The Long Family Group Chat Name');
    for (const url of calls()) expect(url.startsWith('/api/guest')).toBe(true);
  });
});
