import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { http, HttpResponse } from 'msw';
import { server } from '../test/setup';
import { renderWithProviders } from '../test/render';
import type { UserProfile } from '../types/api';
import Beloved from './Beloved';

/**
 * The standalone Beloved app's own gate: who may even see it, and what they
 * see before the vault is open. The server enforces the same rules on every
 * Beloved request; this page keeps the content out of sight for everyone else
 * (children, guests, the system account, a father who is not in the couple)
 * and opens on the couple's lock screen, never on the page itself, until the
 * shared vault is unlocked. The unlock itself (real crypto) is covered by the
 * Playwright suite; here the key material is a dummy record.
 */

// The signed-in person is a parent of the couple by default; a test for
// another role sets ``authUser.current`` first.
const authUser = vi.hoisted(() => ({
  current: {} as UserProfile,
}));

const vaultState = vi.hoisted(() => ({ unlocked: false }));

vi.mock('../context/AuthContext', async (importActual) => {
  const actual = await importActual<typeof import('../context/AuthContext')>();
  return { ...actual, useAuth: () => ({ user: authUser.current, token: 'test' }) };
});

vi.mock('../lib/privateChatSession', () => {
  const listeners = new Set<() => void>();
  const vault = {
    get unlocked() { return vaultState.unlocked; },
    subscribe: (fn: () => void) => { listeners.add(fn); return () => listeners.delete(fn); },
  };
  return {
    vaultFor: () => vault,
    chatShown: vi.fn(),
    chatLeft: vi.fn(),
  };
});

vi.mock('../components/chat/PrivateChatThread', async (importActual) => {
  const actual = await importActual<typeof import('../components/chat/PrivateChatThread')>();
  return {
    ...actual,
    default: (props: { conversation: { token: string; last_read?: number; last_common_read?: number } }) => (
      <div
        data-testid="private-chat-thread"
        data-token={props.conversation.token}
        data-last-read={props.conversation.last_read}
        data-last-common-read={props.conversation.last_common_read}
      />
    ),
  };
});

vi.mock('../components/chat/useTalkLongPoll', () => ({
  useTalkLongPoll: () => true,
}));

const SEC = Math.floor(Date.now() / 1000);

function person(overrides: Partial<UserProfile> = {}): UserProfile {
  return {
    id: 1, username: 'parent', display_name: 'Parent', role: 'user', is_admin: false,
    family_role: 'father', is_minor: false, is_system_default: false,
    ...overrides,
  };
}

// The couple's beloved chat. Dummy crypto: this suite never unlocks, it only
// checks what a parent sees before the vault is open.
const CHAT = {
  token: 'roomcouple1', members: ['parent', 'robin'], partner: 'robin', partner_name: 'Robin',
  created_by: 'robin', created_at: SEC - 86400, version: 2,
  kdf: { name: 'PBKDF2-SHA256', salt: 'c2FsdHNhbHRzYWx0c2FsdA==', iterations: 600000 },
  wrapped_key: { iv: 'aXZpdml2aXZpdml2', ct: 'Y3Q=' },
  verifier: { iv: 'aXZpdml2aXZpdml2', ct: 'Y3Q=' },
  beloved: true,
};

const statusOf = (chats: unknown[]) => ({
  eligible: true, reason: null, min_iterations: 600000,
  partners: [{ username: 'robin', display_name: 'Robin' }], chats,
});

/**
 * Answers the two endpoints every eligible opening calls (the family
 * directory for the shortcut target, the status for the couple's chat) and
 * counts the status calls so a test can prove it was never made.
 */
function mockPage(chats: unknown[], statusCalls: number[] = []): number[] {
  server.use(
    http.get('/api/users/family-directory', () => HttpResponse.json([])),
    http.get('/api/private-chat/status', () => {
      statusCalls.push(1);
      return HttpResponse.json(statusOf(chats));
    }),
    http.get('/api/private-chat/chats/:token/messages', () => HttpResponse.json({ status: 'SUCCESS', detail: { messages: [] } })),
  );
  return statusCalls;
}

describe('Beloved page', () => {
  it('never shows a child Beloved, and never even asks for the couple chat', async () => {
    vaultState.unlocked = false;
    authUser.current = person({ username: 'kid', family_role: 'child', is_minor: true });
    const statusCalls = mockPage([CHAT]);
    renderWithProviders(<Beloved />);

    expect(await screen.findByTestId('access-refused')).toBeInTheDocument();
    expect(screen.queryByTestId('private-lock')).not.toBeInTheDocument();
    // The status query is gated on eligibility: no request at all.
    expect(statusCalls).toHaveLength(0);
  });

  it('refuses the system default account even with a father role', async () => {
    vaultState.unlocked = false;
    authUser.current = person({ username: 'default', is_system_default: true });
    const statusCalls = mockPage([CHAT]);
    renderWithProviders(<Beloved />);

    expect(await screen.findByTestId('access-refused')).toBeInTheDocument();
    expect(statusCalls).toHaveLength(0);
  });

  it('shows setup flow for an eligible parent when no beloved couple chat exists', async () => {
    vaultState.unlocked = false;
    authUser.current = person({ username: 'otherdad', role: 'admin', is_admin: true });
    const statusCalls = mockPage([{ ...CHAT, token: 'roomother1', beloved: false }]);
    renderWithProviders(<Beloved />);

    // He is a parent, so the status is fetched; no beloved chat means setup/restore is offered.
    expect(await screen.findByTestId('new-private-chat')).toBeInTheDocument();
    expect(statusCalls).toHaveLength(1);
    expect(screen.queryByTestId('private-lock')).not.toBeInTheDocument();
    expect(screen.queryByTestId('access-refused')).not.toBeInTheDocument();
  });

  it('opens a parent of the couple on the lock screen, never on the page itself', async () => {
    vaultState.unlocked = false;
    authUser.current = person();
    mockPage([CHAT]);
    renderWithProviders(<Beloved />);

    expect(await screen.findByTestId('private-lock')).toBeInTheDocument();
    expect(screen.getByTestId('private-password')).toBeInTheDocument();
    expect(screen.getByTestId('private-unlock')).toBeInTheDocument();
    expect(screen.getByText(/Just you and Robin\./)).toBeInTheDocument();
    // The Beloved page itself stays behind the lock.
    expect(screen.queryByTestId('beloved')).not.toBeInTheDocument();
  });

  it('says Opening Beloved... while the status is on its way', async () => {
    vaultState.unlocked = false;
    authUser.current = person();
    let release: (() => void) | undefined;
    const gate = new Promise<void>((resolve) => { release = resolve; });
    server.use(
      http.get('/api/users/family-directory', () => HttpResponse.json([])),
      http.get('/api/private-chat/status', async () => {
        await gate;
        return HttpResponse.json(statusOf([CHAT]));
      }),
      http.get('/api/private-chat/chats/:token/messages', () => HttpResponse.json({ status: 'SUCCESS', detail: { messages: [] } })),
    );
    renderWithProviders(<Beloved />);

    expect(screen.getByRole('status')).toHaveTextContent('Opening Beloved...');
    release?.();
    expect(await screen.findByTestId('private-lock')).toBeInTheDocument();
  });

  it('renders the Chat tab with PrivateChatThread when unlocked', async () => {
    vaultState.unlocked = true;
    authUser.current = person();
    mockPage([CHAT]);
    renderWithProviders(<Beloved />);

    expect(await screen.findByTestId('beloved')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('beloved-tab-chat'));
    expect(await screen.findByTestId('private-chat-thread')).toBeInTheDocument();
    expect(screen.getByTestId('private-chat-thread').getAttribute('data-token')).toBe('roomcouple1');
    const chatContainer = screen.getByTestId('beloved-chat');
    expect(chatContainer).toHaveClass('flex', 'min-h-0', 'flex-1', 'flex-col', 'overflow-hidden');
  });

  it('hands the chat how far each of you has read, so a message can say Read', async () => {
    vaultState.unlocked = true;
    authUser.current = person();
    mockPage([CHAT]);
    server.use(http.get('/api/private-chat/chats/:token/messages', () =>
      HttpResponse.json({ status: 'SUCCESS', detail: { messages: [], last_read: 9, last_common_read: 7 } })));
    renderWithProviders(<Beloved />);

    expect(await screen.findByTestId('beloved')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('beloved-tab-chat'));
    await waitFor(() => expect(screen.getByTestId('private-chat-thread')).toHaveAttribute('data-last-common-read', '7'));
    expect(screen.getByTestId('private-chat-thread')).toHaveAttribute('data-last-read', '9');
  });

  it('non-eligible users still see AccessRefused', async () => {
    vaultState.unlocked = true;
    authUser.current = person({ username: 'guest', role: 'guest' as UserProfile['role'], family_role: undefined });
    const statusCalls = mockPage([CHAT]);
    renderWithProviders(<Beloved />);

    expect(await screen.findByTestId('access-refused')).toBeInTheDocument();
    expect(statusCalls).toHaveLength(0);
  });
});
