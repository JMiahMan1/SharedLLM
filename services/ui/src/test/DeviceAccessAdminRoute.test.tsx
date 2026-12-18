/**
 * The Admin "Device Access" tab and route.
 *
 * Covers the route/deep-link contract (/admin/device-access renders the
 * device-first page next to the hub devices and entity protection panels),
 * the preserved /admin/users deep link, and the anyHub/HubNotConnected
 * gating: with no hub the tab disappears and the route explains why.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { screen, fireEvent } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import Admin from '../pages/Admin';
import { renderWithProviders } from './render';
import { server } from './setup';

const seedEntities = () => {
  server.use(
    http.get('/api/dashboard/entities', () =>
      HttpResponse.json({
        entities: [
          {
            entity_id: 'media_player.living_room_speaker',
            friendly_name: 'Living Room Speaker',
            state: 'idle',
            domain: 'media_player',
            device_id: 'media_player.living_room_speaker',
          },
          {
            entity_id: 'light.living_room',
            friendly_name: 'Living Room Light',
            state: 'off',
            domain: 'light',
            device_id: 'media_player.living_room_speaker',
          },
        ],
      }),
    ),
  );
};

describe('Admin Device Access tab', () => {
  beforeEach(() => {
    seedEntities();
  });

  it('offers a Device Access tab that opens the device-access route', async () => {
    renderWithProviders(<Admin />, { route: '/admin/users' });
    const tab = await screen.findByRole('tab', { name: /device access/i });
    fireEvent.click(tab);
    expect(await screen.findByTestId('device-access-page')).toBeInTheDocument();
  });

  it('renders the device-first page with hub devices and entity protection at the route', async () => {
    renderWithProviders(<Admin />, { route: '/admin/device-access' });

    // The device-first overview itself.
    expect(await screen.findByTestId('device-access-page')).toBeInTheDocument();
    expect(
      await screen.findByTestId('device-access-card-media_player.living_room_speaker'),
    ).toBeInTheDocument();

    // Hub voice satellite ownership lives alongside, kept separate.
    expect(screen.getByText(/Voice satellites, speakers & TVs/)).toBeInTheDocument();

    // Entity protection is part of the same auditing surface (the overview's
    // help text also mentions it, so accept any of the matches).
    expect(screen.getAllByText(/Entity Protection/i).length).toBeGreaterThanOrEqual(1);
  });

  it('preserves the /admin/users deep link with its own device sections', async () => {
    renderWithProviders(<Admin />, { route: '/admin/users' });

    expect(await screen.findByText('Device Assignments')).toBeInTheDocument();
    expect(screen.queryByTestId('device-access-page')).not.toBeInTheDocument();
  });

  it('hides the tab and explains the route when no hub is connected', async () => {
    server.use(
      http.get('/api/integrations/status', () =>
        HttpResponse.json({ homehub: { enabled: false }, home_assistant: { enabled: false } }),
      ),
    );

    renderWithProviders(<Admin />, { route: '/admin/device-access' });

    const notConnected = await screen.findByTestId('hub-not-connected');
    expect(notConnected).toHaveTextContent('Device Access');
    expect(screen.queryByTestId('device-access-page')).not.toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: /device access/i })).not.toBeInTheDocument();
  });
});