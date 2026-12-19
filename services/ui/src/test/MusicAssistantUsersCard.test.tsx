import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { MusicAssistantUsersCard } from '../components/admin/MusicAssistantUsersCard';
import { renderWithProviders } from '../test/render';
import { server } from '../test/setup';

const ACCOUNTS = {
  status: 'SUCCESS',
  server: 'http://music.example.test:8095',
  users: [
    { username: 'Robin', role: 'user', enabled: true },
    { username: 'skye', role: 'admin', enabled: true },
  ],
};

const listAccounts = () => http.get('*/api/media/music-assistant/users', () => HttpResponse.json(ACCOUNTS));

describe('Music Assistant accounts', () => {
  it('lists the accounts Music Assistant has, and links to its own interface', async () => {
    server.use(listAccounts());
    renderWithProviders(<MusicAssistantUsersCard />);

    expect(await screen.findByText('Robin')).toBeInTheDocument();
    expect(screen.getByText('skye')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /open music assistant/i })).toHaveAttribute(
      'href',
      ACCOUNTS.server,
    );
  });

  it('will not send a password shorter than Music Assistant accepts', async () => {
    server.use(listAccounts());
    renderWithProviders(<MusicAssistantUsersCard />);
    const user = userEvent.setup();

    const field = await screen.findByLabelText('Music Assistant password for Robin');
    await user.type(field, 'short');
    expect(screen.getByTestId('ma-password-robin')).toBeDisabled();

    await user.type(field, '-enough');
    expect(screen.getByTestId('ma-password-robin')).toBeEnabled();
  });

  it('sets the password for that person and clears the field afterwards', async () => {
    let sent: unknown = null;
    server.use(
      listAccounts(),
      http.post('*/api/media/music-assistant/users/password', async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ status: 'SUCCESS', username: 'Robin', changed: true });
      }),
    );
    renderWithProviders(<MusicAssistantUsersCard />);
    const user = userEvent.setup();

    const field = await screen.findByLabelText('Music Assistant password for Robin');
    await user.type(field, 'long-enough');
    await user.click(screen.getByTestId('ma-password-robin'));

    await waitFor(() => expect(sent).toEqual({ username: 'Robin', password: 'long-enough' }));
    await waitFor(() => expect(field).toHaveValue(''));
  });

  it('says so when Music Assistant cannot be read', async () => {
    server.use(
      http.get('*/api/media/music-assistant/users', () =>
        HttpResponse.json({ status: 'FAILURE', message: 'HomeHub unreachable' }, { status: 502 }),
      ),
    );
    renderWithProviders(<MusicAssistantUsersCard />);

    expect(await screen.findByText(/could not load the music assistant accounts/i)).toBeInTheDocument();
  });

  // The unified login (docs/UNIFIED_LOGIN.md): "Sign in with Home Assistant"
  // routes through Jarvis; the card shows and (re)makes the Home Assistant link.
  it('shows the Home Assistant link status and that Jarvis sign-in is available', async () => {
    server.use(
      listAccounts(),
      http.get('*/api/media/music-assistant/hub-link/status', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          connected: true,
          hub_url: 'http://homehub.example.test:8123',
          sso_available: true,
        }),
      ),
    );
    renderWithProviders(<MusicAssistantUsersCard />);

    expect(await screen.findByTestId('ma-hub-link-state')).toHaveTextContent(
      /Linked to http:\/\/homehub\.example\.test:8123\./,
    );
    expect(screen.getByTestId('ma-hub-link-state')).toHaveTextContent(/Jarvis sign-in is available\./);
    expect(screen.getByTestId('ma-hub-link-connect')).toHaveTextContent(/Reconnect/);
    expect(screen.queryByTestId('ma-hub-link-warning')).toBeNull();
  });

  it('reconnects the Music Assistant plugin through the hub', async () => {
    let sent: unknown = null;
    server.use(
      listAccounts(),
      http.get('*/api/media/music-assistant/hub-link/status', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          connected: false,
          hub_url: 'http://homehub.example.test:8123',
          sso_available: false,
        }),
      ),
      http.post('*/api/media/music-assistant/hub-link', async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({
          status: 'SUCCESS',
          instance_id: 'i1',
          hub_url: 'http://homehub.example.test:8123',
        });
      }),
    );
    renderWithProviders(<MusicAssistantUsersCard />);
    const user = userEvent.setup();

    expect(await screen.findByTestId('ma-hub-link-state')).toHaveTextContent(/not linked to the hub yet/i);
    expect(screen.getByTestId('ma-hub-link-connect')).toHaveTextContent(/^Connect/);
    await user.click(screen.getByTestId('ma-hub-link-connect'));

    await waitFor(() =>
      expect(sent).toEqual({ hub_url: 'http://homehub.example.test:8123' }),
    );
  });

  it('keeps the Connect button reachable when the link status cannot be read', async () => {
    let posted = false;
    server.use(
      listAccounts(),
      http.get('*/api/media/music-assistant/hub-link/status', () =>
        HttpResponse.json({ status: 'FAILURE', message: 'HomeHub unreachable' }, { status: 502 }),
      ),
      http.post('*/api/media/music-assistant/hub-link', () => {
        posted = true;
        return HttpResponse.json({ status: 'SUCCESS', instance_id: 'i1' });
      }),
    );
    renderWithProviders(<MusicAssistantUsersCard />);
    const user = userEvent.setup();

    expect(await screen.findByText(/could not read the home assistant link status/i)).toBeInTheDocument();
    // Not knowing the state must not lock the admin out of retrying the link.
    await user.click(screen.getByTestId('ma-hub-link-connect'));

    await waitFor(() => expect(posted).toBe(true));
  });

  it('says why Jarvis sign-in is not available', async () => {
    server.use(
      listAccounts(),
      http.get('*/api/media/music-assistant/hub-link/status', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          connected: true,
          hub_url: 'http://homehub.example.test:8123',
          sso_available: false,
          sso_reason:
            'The Jarvis UI address is not configured (JARVIS_UI_URL, or JARVIS_HOST as its public address); see docs/UNIFIED_LOGIN.md.',
        }),
      ),
    );
    renderWithProviders(<MusicAssistantUsersCard />);

    expect(await screen.findByTestId('ma-hub-link-sso-reason')).toHaveTextContent(/JARVIS_UI_URL/);
  });

  it('relays the loopback browser sign-in warning from the hub', async () => {
    server.use(
      listAccounts(),
      http.get('*/api/media/music-assistant/hub-link/status', () =>
        HttpResponse.json({
          status: 'SUCCESS',
          connected: true,
          hub_url: 'http://127.0.0.1:8123',
          sso_available: false,
          browser_signin: 'The hub address is a loopback URL only this machine can reach.',
        }),
      ),
    );
    renderWithProviders(<MusicAssistantUsersCard />);

    expect(await screen.findByTestId('ma-hub-link-warning')).toHaveTextContent(
      /loopback URL only this machine can reach/i,
    );
  });
});
