import { screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { MusicAssistantAccountsSection } from '../components/admin/MusicAssistantAccountsSection';
import { renderWithProviders } from './render';
import { server } from './setup';

const ACCOUNTS = {
  status: 'SUCCESS',
  server: 'http://music.example.test:8095',
  users: [
    { username: 'Robin', role: 'user', enabled: true },
    { username: 'skye', role: 'admin', enabled: true },
  ],
};

describe('Music Assistant accounts section', () => {
  it('sits on the Integrations page for admins, explaining how the accounts work', async () => {
    server.use(http.get('*/api/media/music-assistant/users', () => HttpResponse.json(ACCOUNTS)));
    renderWithProviders(<MusicAssistantAccountsSection isAdmin />);

    expect(await screen.findByTestId('ma-accounts-admin')).toBeInTheDocument();
    expect(
      await screen.findByText(/random password nobody knows/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/before they sign in/i)).toBeInTheDocument();
    expect(await screen.findByText('Robin')).toBeInTheDocument();
    expect(screen.getByText('skye')).toBeInTheDocument();
  });

  it('stays hidden from members', () => {
    renderWithProviders(<MusicAssistantAccountsSection isAdmin={false} />);
    expect(screen.queryByTestId('ma-accounts-admin')).not.toBeInTheDocument();
  });
});
