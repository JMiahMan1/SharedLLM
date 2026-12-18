import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { DeviceAccessPage } from '../components/admin/DeviceAccessPage';
import type { DeviceAssignment, UserProfile, EntityProtection } from '../types/api';
import { renderWithProviders } from './render';
import { server } from './setup';

vi.mock('../components/admin/DeviceAccessSheet', () => ({
  DeviceAccessSheet: ({ onClose, deviceId }: { onClose: () => void; deviceId: string }) => (
    <div data-testid="device-access-sheet" data-device-id={deviceId}>
      <button onClick={onClose} data-testid="close-sheet">Close</button>
    </div>
  ),
}));

vi.mock('react-hot-toast', () => ({
  default: { success: vi.fn(), error: vi.fn() },
}));

const createDeviceAssignment = (overrides: Partial<DeviceAssignment> = {}): DeviceAssignment => ({
  id: 1,
  device_id: 'media_player.living_room_speaker',
  user_id: 1,
  username: 'default',
  revoked: false,
  ...overrides,
});

const createUser = (overrides: Partial<UserProfile> = {}): UserProfile => ({
  id: 1,
  username: 'default',
  display_name: 'Default User',
  full_name: 'Shared/Default User',
  role: 'admin',
  is_admin: true,
  has_password: true,
  ...overrides,
});

const createEntity = (entityId: string, deviceId?: string) => ({
  entity_id: entityId,
  friendly_name: entityId.replace('.', '_'),
  state: 'off',
  domain: entityId.split('.')[0],
  device_id: deviceId || null,
});

const createProtection = (overrides: Partial<EntityProtection> = {}): EntityProtection => ({
  entity_id: 'light.kitchen',
  permitted_usernames: [],
  granted_by: 'default',
  granted_at: '2026-01-01T00:00:00+00:00',
  ...overrides,
});

let assignments: DeviceAssignment[] = [];
let entities: ReturnType<typeof createEntity>[] = [];
let protections: EntityProtection[] = [];

const seedServer = () => {
  server.use(
    http.get('/api/users', () => HttpResponse.json([])),
    http.get('/api/auth/discover', () =>
      HttpResponse.json({ users: [], warnings: [], errors: [] })
    ),
    http.get('/api/users/devices', () => HttpResponse.json(assignments)),
    http.get('/api/entities', () => HttpResponse.json(entities)),
    http.get('/api/entity-protection', () => HttpResponse.json(protections)),
  );
};

describe('DeviceAccessPage', () => {
  beforeEach(() => {
    assignments = [];
    entities = [];
    protections = [];
    seedServer();
  });

  it('shows loading state when data is being fetched', async () => {
    renderWithProviders(<DeviceAccessPage users={[]} />);
    expect(screen.getByText('Loading device access...')).toBeInTheDocument();
  });

  it('shows empty state when no devices have assignments', async () => {
    assignments = [];
    entities = [createEntity('media_player.test_speaker')];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    // Wait for loading to complete
    await screen.findByText('No devices with entity assignments found.');
  });

  it('displays device cards with full access users', async () => {
    assignments = [createDeviceAssignment({ username: 'alice' })];
    entities = [createEntity('media_player.test_device', 'media_player.test_device')];
    protections = [];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const card = await screen.findByTestId('device-access-card-media_player.test_device');
    expect(card).toBeInTheDocument();
    expect(screen.getByText(/Full access: 1 user/)).toBeInTheDocument();
  });

  it('shows correct summary for single user with full access', async () => {
    assignments = [createDeviceAssignment({ username: 'alice' })];
    entities = [createEntity('media_player.test_device', 'media_player.test_device')];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    expect(await screen.findByText('Full access: 1 user')).toBeInTheDocument();
  });

  it('shows correct summary for multiple users with full access', async () => {
    assignments = [
      createDeviceAssignment({ username: 'alice' }),
      createDeviceAssignment({ username: 'bob' }),
    ];
    entities = [createEntity('media_player.test_device', 'media_player.test_device')];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    expect(await screen.findByText('Full access: 2 users')).toBeInTheDocument();
  });

  it('shows correct summary for no access', async () => {
    assignments = [];
    entities = [createEntity('media_player.test_device', 'media_player.test_device')];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    expect(await screen.findByText('None')).toBeInTheDocument();
  });

  it('opens device access sheet when Manage Access button is clicked', async () => {
    assignments = [createDeviceAssignment({ username: 'alice' })];
    entities = [createEntity('media_player.test_device', 'media_player.test_device')];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const button = await screen.findByTestId('open-access-sheet-media_player.test_device');
    fireEvent.click(button);

    expect(await screen.findByTestId('device-access-sheet')).toBeInTheDocument();
  });

  it('closes device access sheet when close button is clicked', async () => {
    assignments = [createDeviceAssignment({ username: 'alice' })];
    entities = [createEntity('media_player.test_device', 'media_player.test_device')];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const button = await screen.findByTestId('open-access-sheet-media_player.test_device');
    fireEvent.click(button);

    expect(await screen.findByTestId('device-access-sheet')).toBeInTheDocument();

    const closeButton = screen.getByTestId('close-sheet');
    fireEvent.click(closeButton);

    expect(screen.queryByTestId('device-access-sheet')).not.toBeInTheDocument();
  });

  it('displays device ID in monospace font', async () => {
    assignments = [createDeviceAssignment()];
    entities = [createEntity('media_player.test_device', 'media_player.living_room_speaker')];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    expect(await screen.findByTestId('device-id-media_player.living_room_speaker')).toBeInTheDocument();
  });

  it('shows help text about device access vs hub owner', async () => {
    assignments = [];
    entities = [];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    expect(await screen.findByText('Device access vs. Hub owner')).toBeInTheDocument();
    expect(screen.getByText(/Hub devices \(voice satellites, speakers, TVs\)/)).toBeInTheDocument();
  });

  it('shows help text about entity protection precedence', async () => {
    assignments = [];
    entities = [];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    expect(await screen.findByText('Entity Protection takes precedence')).toBeInTheDocument();
  });

  it('refreshes data when refresh button is clicked', async () => {
    assignments = [createDeviceAssignment()];
    entities = [createEntity('media_player.test_device', 'media_player.test_device')];
    
    let fetchCount = 0;
    server.use(
      http.get('/api/users/devices', () => {
        fetchCount++;
        return HttpResponse.json(assignments);
      }),
    );

    renderWithProviders(<DeviceAccessPage users={[]} />);

    await screen.findByText('Full access: 1 user');
    expect(fetchCount).toBe(1);

    const refreshButton = screen.getByRole('button', { name: /refresh/i });
    fireEvent.click(refreshButton);

    await waitFor(() => {
      expect(fetchCount).toBe(2);
    });
  });

  it('displays Shield icon with emerald color', async () => {
    assignments = [];
    entities = [];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    await screen.findByText('Loading device access...');
    // Check for the shield icon (it has class text-emerald-300)
    const shield = document.querySelector('.text-emerald-300');
    expect(shield).toBeInTheDocument();
  });

  it('shows correct entity count in card', async () => {
    assignments = [createDeviceAssignment()];
    entities = [
      createEntity('media_player.test_device', 'media_player.test_device'),
      createEntity('light.test_light', 'media_player.test_device'),
      createEntity('switch.test_switch', 'media_player.test_device'),
    ];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const card = await screen.findByTestId('device-access-card-media_player.test_device');
    expect(card).toHaveTextContent('Entities: 3');
  });
});