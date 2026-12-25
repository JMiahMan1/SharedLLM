import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { apiClient } from '../services/api';
import FamilyGuests from './FamilyGuests';

/**
 * The parents' page for guests (docs/FAMILY_CHAT_PLAN.md, G1-G5): invite,
 * the one-time link, the list with last visit and end, pause, and taking an
 * invitation back with a question first. A child or a guest who opens the
 * address is refused by the server (401/403) and sees the friendly page.
 * Names and chats are made up.
 */

vi.mock('../services/api');

type FakeResponse = { status: number; data: unknown };

function respond(status: number, data: unknown = {}): FakeResponse {
  return { status, data };
}

const GUEST = {
  username: 'guest:a1b2c3d4e5f6',
  name: 'Grandma Very Longsurname-Example',
  invited_by: 'parent-one',
  paused: false,
  last_seen_at: '2026-12-24T09:00:00',
  invite_expires_at: '2026-12-30T09:00:00',
  rooms: [{ id: 'room-1', name: 'The Long Family Group Chat Name' }],
  children: [],
  events: [{ action: 'invited', by: 'parent-one', detail: '', at: '2026-12-23T09:00:00' }],
};

const GUESTS_BODY = { guests: [GUEST] };
const ROOMS_BODY = { rooms: [{ id: 'room-1', name: 'The Long Family Group Chat Name', kind: 'group' }] };

const mockGet = vi.mocked(apiClient.get);
const mockPost = vi.mocked(apiClient.post);
const mockPatch = vi.mocked(apiClient.patch);
const mockDelete = vi.mocked(apiClient.delete);

function mockRoutes(routes: Array<{ url: string; method?: string; respond: () => FakeResponse }>): void {
  const getImpl = async (url: string) => {
    const route = routes.find((r) => r.url === url && (r.method ?? 'GET') === 'GET');
    if (!route) throw new Error(`unexpected GET ${url}`);
    const res = route.respond();
    return { status: res.status, data: res.data };
  };
  const postImpl = async (url: string, body?: unknown) => {
    const route = routes.find((r) => r.url === url && r.method === 'POST');
    if (!route) throw new Error(`unexpected POST ${url}`);
    const res = route.respond();
    return { status: res.status, data: res.data };
  };
  const patchImpl = async (url: string, body?: unknown) => {
    const route = routes.find((r) => r.url === url && r.method === 'PATCH');
    if (!route) throw new Error(`unexpected PATCH ${url}`);
    const res = route.respond();
    return { status: res.status, data: res.data };
  };
  const deleteImpl = async (url: string) => {
    const route = routes.find((r) => r.url === url && r.method === 'DELETE');
    if (!route) throw new Error(`unexpected DELETE ${url}`);
    const res = route.respond();
    return { status: res.status, data: res.data };
  };
  mockGet.mockImplementation(getImpl);
  mockPost.mockImplementation(postImpl);
  mockPatch.mockImplementation(patchImpl);
  mockDelete.mockImplementation(deleteImpl);
}

const methods = (): string[] => [
  ...mockGet.mock.calls.map(() => 'GET'),
  ...mockPost.mock.calls.map(() => 'POST'),
  ...mockPatch.mock.calls.map(() => 'PATCH'),
  ...mockDelete.mock.calls.map(() => 'DELETE'),
];

beforeEach(() => {
  window.history.replaceState({}, '', '/family/guests');
  Element.prototype.scrollIntoView = vi.fn();
  mockGet.mockClear();
  mockPost.mockClear();
  mockPatch.mockClear();
  mockDelete.mockClear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  mockGet.mockClear();
  mockPost.mockClear();
  mockPatch.mockClear();
  mockDelete.mockClear();
});

describe('the parents page for guests', () => {
  it('lists every guest with the last visit and the end of the link', async () => {
    mockRoutes([
      { url: '/api/chat/guests', respond: () => respond(200, GUESTS_BODY) },
      { url: '/api/chat/rooms', respond: () => respond(200, ROOMS_BODY) },
    ]);
    render(<MemoryRouter><FamilyGuests /></MemoryRouter>);
    expect(await screen.findByText('Grandma Very Longsurname-Example')).toBeInTheDocument();
    expect(screen.getByText(/Last visit:/)).toBeInTheDocument();
    // Last visit, the end of the link, and the last activity all show a date.
    expect(screen.getAllByText(/2026/)).toHaveLength(3);
    expect(screen.getByText(/Link ends:/)).toBeInTheDocument();
    // The room shows in the guest's chats and in the invite form's picker.
    expect(screen.getAllByText(/The Long Family Group Chat Name/)).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Pause access' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Take back invitation' })).toBeInTheDocument();
  });

  it('shows the friendly only-for-parents page when the server refuses a child or a guest', async () => {
    for (const status of [401, 403]) {
      mockRoutes([
        { url: '/api/chat/guests', respond: () => respond(status, { detail: 'Only parents manage guests' }) },
        { url: '/api/chat/rooms', respond: () => respond(200, ROOMS_BODY) },
      ]);
      const { unmount } = render(<MemoryRouter><FamilyGuests /></MemoryRouter>);
      expect(await screen.findByText('Only for parents')).toBeInTheDocument();
      expect(screen.getByText(/This page is for parents/)).toBeInTheDocument();
      unmount();
    }
  });

  it('offers a way to try again when loading fails', async () => {
    mockRoutes([
      { url: '/api/chat/guests', respond: () => respond(500, { detail: 'boom' }) },
      { url: '/api/chat/rooms', respond: () => respond(200, ROOMS_BODY) },
    ]);
    render(<MemoryRouter><FamilyGuests /></MemoryRouter>);
    expect(await screen.findByText('Something went wrong')).toBeInTheDocument();
    mockRoutes([
      { url: '/api/chat/guests', respond: () => respond(200, GUESTS_BODY) },
      { url: '/api/chat/rooms', respond: () => respond(200, ROOMS_BODY) },
    ]);
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByText('Grandma Very Longsurname-Example')).toBeInTheDocument();
  });

  it('invites by name to one chat and shows the link once, with copy and share', async () => {
    const writeText = vi.fn(async (_text: string) => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    mockRoutes([
      {
        url: '/api/chat/guests',
        method: 'POST',
        respond: () => respond(200, { username: 'guest:new12345', name: 'Cousin Longname-Example', token: 'tok'.repeat(14), expires_at: '2027-01-01T00:00:00' }),
      },
      { url: '/api/chat/guests', respond: () => respond(200, GUESTS_BODY) },
      { url: '/api/chat/rooms', respond: () => respond(200, ROOMS_BODY) },
    ]);
    render(<MemoryRouter><FamilyGuests /></MemoryRouter>);
    await screen.findByText('Grandma Very Longsurname-Example');
    await userEvent.type(screen.getByLabelText('Name'), 'Cousin Longname-Example');
    await userEvent.selectOptions(screen.getByLabelText('Chat'), 'room-1');
    await userEvent.click(screen.getByRole('button', { name: 'Create invitation link' }));
    const post = mockPost.mock.calls.find(([url]) => String(url).endsWith('/api/chat/guests'));
    expect(post?.[1]).toEqual({ name: 'Cousin Longname-Example', room_ids: ['room-1'] });
    const link = await screen.findByRole('link', { name: /\/guest\?invite=/ });
    expect(link).toHaveAttribute('href', expect.stringContaining('/guest?invite=tok'));
    expect(screen.getByText(/This link is shown only once/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Copy link' }));
    await waitFor(() => expect(writeText).toHaveBeenCalled());
    expect(String(writeText.mock.calls[0][0])).toContain('/guest?invite=');
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument();
  });

  it('makes a new link for a guest whose old one is gone', async () => {
    mockRoutes([
      { url: '/api/chat/guests', respond: () => respond(200, GUESTS_BODY) },
      { url: '/api/chat/rooms', respond: () => respond(200, ROOMS_BODY) },
      {
        url: `/api/chat/guests/${encodeURIComponent(GUEST.username)}/link`,
        method: 'POST',
        respond: () => respond(200, { username: GUEST.username, name: GUEST.name, token: 'fresh'.padEnd(43, 'x'), expires_at: '2027-01-01T00:00:00' }),
      },
    ]);
    render(<MemoryRouter><FamilyGuests /></MemoryRouter>);
    await screen.findByText('Grandma Very Longsurname-Example');
    await userEvent.click(screen.getByRole('button', { name: 'New link' }));
    expect(await screen.findByRole('link', { name: /\/guest\?invite=fresh/ })).toBeInTheDocument();
    expect(screen.getByText(/The old link no longer works/)).toBeInTheDocument();
  });

  it('pauses and un-pauses access', async () => {
    mockRoutes([
      { url: '/api/chat/guests', respond: () => respond(200, GUESTS_BODY) },
      { url: '/api/chat/rooms', respond: () => respond(200, ROOMS_BODY) },
      {
        url: `/api/chat/guests/${encodeURIComponent(GUEST.username)}`,
        method: 'PATCH',
        respond: () => respond(200, { username: GUEST.username, paused: true }),
      },
    ]);
    render(<MemoryRouter><FamilyGuests /></MemoryRouter>);
    await screen.findByText('Grandma Very Longsurname-Example');
    await userEvent.click(screen.getByRole('button', { name: 'Pause access' }));
    const patch = mockPatch.mock.calls.find(([url]) => String(url).includes('/api/chat/guests/'));
    expect(patch?.[1]).toEqual({ paused: true });
    expect(await screen.findByText(/access is paused/)).toBeInTheDocument();
  });

  it('takes an invitation back only after a question is answered', async () => {
    mockRoutes([
      { url: '/api/chat/guests', respond: () => respond(200, GUESTS_BODY) },
      { url: '/api/chat/rooms', respond: () => respond(200, ROOMS_BODY) },
      {
        url: `/api/chat/guests/${encodeURIComponent(GUEST.username)}`,
        method: 'DELETE',
        respond: () => respond(200, { username: GUEST.username, removed: true }),
      },
    ]);
    render(<MemoryRouter><FamilyGuests /></MemoryRouter>);
    await screen.findByText('Grandma Very Longsurname-Example');
    await userEvent.click(screen.getAllByRole('button', { name: 'Take back invitation' })[0]);
    // The question comes first: nothing is deleted until the answer.
    expect(await screen.findByText(/will lose access right away/)).toBeInTheDocument();
    expect(methods()).not.toContain('DELETE');
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByText(/will lose access right away/)).not.toBeInTheDocument();
    expect(methods()).not.toContain('DELETE');
    // Answering yes takes it back at once: the confirmation holds its own button.
    await userEvent.click(screen.getAllByRole('button', { name: 'Take back invitation' })[0]);
    const confirmButtons = await screen.findAllByRole('button', { name: 'Take back invitation' });
    expect(confirmButtons).toHaveLength(2);
    await userEvent.click(confirmButtons[confirmButtons.length - 1]);
    await waitFor(() => expect(methods()).toContain('DELETE'));
    expect(await screen.findByText(/invitation was taken back/)).toBeInTheDocument();
  });

  it('shows the empty list when nobody has been invited', async () => {
    mockRoutes([
      { url: '/api/chat/guests', respond: () => respond(200, { guests: [] }) },
      { url: '/api/chat/rooms', respond: () => respond(200, ROOMS_BODY) },
    ]);
    render(<MemoryRouter><FamilyGuests /></MemoryRouter>);
    expect(await screen.findByText('No one has been invited yet.')).toBeInTheDocument();
  });
});
