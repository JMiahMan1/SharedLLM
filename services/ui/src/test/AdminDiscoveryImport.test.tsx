import { describe, it, expect, afterEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { server } from './setup';
import { renderWithProviders } from './render';
import Admin from '../pages/Admin';

/**
 * Importing a discovered user must keep the discovered email (and, for a
 * Mailcow mailbox, the mailbox address/login) so OIDC email claims resolve to
 * the mailbox out of the box.
 */
describe('admin discovery import keeps email', () => {
  afterEach(() => server.resetHandlers());

  async function importFirstDiscovered(discovered: Record<string, unknown>[]) {
    const createdBodies: Array<Record<string, unknown>> = [];
    server.use(
      http.get('/api/auth/discover', () =>
        HttpResponse.json({ users: discovered, warnings: [], errors: [] })
      ),
      http.post('/api/users', async ({ request }) => {
        const body = await request.json() as Record<string, unknown>;
        createdBodies.push(body);
        return HttpResponse.json({
          id: 99,
          display_name: body.full_name || body.username,
          is_system_default: false,
          ...body,
        });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<Admin />, { route: '/admin/users' });
    await screen.findByText(`@${String(discovered[0].username)}`);
    const buttons = await screen.findAllByRole('button', { name: /^Import$/ });
    expect(buttons).toHaveLength(discovered.length);
    await user.click(buttons[0]);
    await waitFor(() => expect(createdBodies).toHaveLength(1));
    return createdBodies[0];
  }

  it('passes trimmed email and Mailcow mailbox fields for a Mailcow user', async () => {
    const body = await importFirstDiscovered([
      {
        username: 'mom',
        source: 'Home Assistant + Mailcow',
        display_name: 'Mom',
        email: '  mom@example.com  ',
        mail_address: 'mom@example.com',
        mailcow_address: 'mom@example.com',
      },
    ]);
    expect(body.username).toBe('mom');
    expect(body.email).toBe('mom@example.com');
    expect(body.mail_user).toBe('mom@example.com');
    expect(body.mailcow_address).toBe('mom@example.com');
  });

  it('passes email for a non-Mailcow discovered user without Mailcow fields', async () => {
    const body = await importFirstDiscovered([
      {
        username: 'alex',
        source: 'Home Assistant',
        display_name: 'Alex',
        email: 'alex@example.com',
      },
    ]);
    expect(body.username).toBe('alex');
    expect(body.email).toBe('alex@example.com');
    expect(body.mail_user).toBeUndefined();
    expect(body.mailcow_address).toBeUndefined();
  });
});
