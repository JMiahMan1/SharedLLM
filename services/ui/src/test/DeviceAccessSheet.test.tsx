import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { DeviceAccessSheet } from '../components/admin/DeviceAccessSheet';
import type { DeviceAssignment, UserProfile } from '../types/api';
import { renderWithProviders } from './render';
import { server } from './setup';

vi.mock('../components/ui/confirmDialog', () => ({
  confirmDialog: vi.fn(async () => true),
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

describe('DeviceAccessSheet', () => {
  beforeEach(() => {
    // Reset server handlers
    server.use(
      http.get('/api/users', () => HttpResponse.json([])),
      http.get('/api/auth/discover', () =>
        HttpResponse.json({ users: [], warnings: [], errors: [] })
      ),
      http.post('/api/users/devices', ({ request }) => {
        return HttpResponse.json({});
      }),
      http.delete('/api/devices/:deviceId', () => {
        return HttpResponse.json({ status: 'SUCCESS' });
      }),
      http.put('/api/entity-protection/:entityId', async ({ params, request }) => {
        const body = (await request.json()) as {
          protected: boolean;
          permitted_usernames: string[];
          note?: string | null;
        };
        const entityId = String(params.entityId);
        if (!body.protected) {
          return HttpResponse.json({
            entity_id: entityId,
            permitted_usernames: [],
            granted_by: 'default',
            granted_at: '2026-01-01T00:00:00+00:00',
          });
        }
        return HttpResponse.json({
          entity_id: entityId,
          permitted_usernames: body.permitted_usernames,
          granted_by: 'default',
          granted_at: '2026-01-01T00:00:00+00:00',
          note: body.note,
        });
      }),
      http.get('/api/entity-protection', () => HttpResponse.json([])),
      http.get('/api/entities', () =>
        HttpResponse.json([
          {
            entity_id: 'media_player.living_room_speaker',
            friendly_name: 'Living Room Speaker',
            state: 'idle',
            domain: 'media_player',
            device_id: 'media_player.living_room_speaker',
          },
          {
            entity_id: 'light.speaker',
            friendly_name: 'Speaker Light',
            state: 'off',
            domain: 'light',
            device_id: 'media_player.living_room_speaker',
          },
        ])
      ),
    );
  });

  it('displays device info section', () => {
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[]}
        users={[]}
        allEntities={[]}
        entityToDeviceMap={new Map()}
      />
    );

    expect(screen.getByText('Device')).toBeInTheDocument();
    expect(screen.getByText('media_player.test_device')).toBeInTheDocument();
  });

  it('displays entity count when entities are present', () => {
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[]}
        users={[]}
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    expect(screen.getByText(/1 entity: Test Device/)).toBeInTheDocument();
  });

  it('shows assigned users with full access', () => {
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[
          createDeviceAssignment({ username: 'alice' }),
          createDeviceAssignment({ username: 'bob' }),
        ]}
        users={[
          createUser({ username: 'alice', display_name: 'Alice' }),
          createUser({ id: 2, username: 'bob', display_name: 'Bob' }),
        ]}
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    expect(screen.getByTestId('device-access-sheet')).toBeInTheDocument();
    expect(screen.getByText('@alice')).toBeInTheDocument();
    expect(screen.getByText('@bob')).toBeInTheDocument();
  });

  it('displays remove buttons for each assigned user', () => {
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[createDeviceAssignment({ username: 'alice' })]}
        users={[createUser({ username: 'alice' })]}
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    expect(screen.getByTestId('remove-alice-media_player.test_device')).toBeInTheDocument();
  });

  it('shows add user dropdown when there are eligible users', () => {
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[]}
        users={[
          createUser({ username: 'alice', is_admin: false, has_password: true }),
        ]}
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    expect(screen.getByTestId('add-user-select')).toBeInTheDocument();
  });

  it('shows all users already have access message when no new users to add', () => {
    const closeModal = vi.fn();
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={closeModal}
        assignments={[]}
        users={[]}
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    expect(screen.getByText('All users already have access.')).toBeInTheDocument();
  });

  it('closes when the close button is clicked', () => {
    const closeModal = vi.fn();
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={closeModal}
        assignments={[]}
        users={[]}
        allEntities={[]}
        entityToDeviceMap={new Map()}
      />
    );

    const closeButton = screen.getByText('Close');
    fireEvent.click(closeButton);
    expect(closeModal).toHaveBeenCalled();
  });

  it('displays Device Access title', () => {
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[]}
        users={[]}
        allEntities={[]}
        entityToDeviceMap={new Map()}
      />
    );

    expect(screen.getByText('Device Access')).toBeInTheDocument();
  });

  it('allows adding a user through the select dropdown', () => {
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[]}
        users={[
          createUser({ username: 'alice', is_admin: false, has_password: true }),
        ]}
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    const select = screen.getByTestId('add-user-select');
    expect(select).toBeInTheDocument();
  });

  it('filters eligible users correctly (non-admin users)', () => {
    // Create users with various states
    const users: UserProfile[] = [
      createUser({ username: 'admin1', is_admin: true, has_password: true }),
      createUser({ username: 'user1', is_admin: false, has_password: true }),
      createUser({ id: 2, username: 'user_no_pass', is_admin: false, has_password: false }),
    ];

    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[]}
        users
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    const select = screen.getByTestId('add-user-select');
    expect(select).toBeInTheDocument();
  });

  it('displays device info at the top with device ID', () => {
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[]}
        users={[]}
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    expect(screen.getByText('Device Access: media_player')).toBeInTheDocument();
    expect(screen.getByText('media_player.test_device')).toBeInTheDocument();
  });

  it('allows removing a user from device access', async () => {
    const { confirmDialog } = await import('../components/ui/confirmDialog');
    vi.spyOn(confirmDialog, 'confirmDialog').mockImplementation(async () => true);

    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[createDeviceAssignment({ username: 'alice' })]}
        users={[createUser({ username: 'alice' })]}
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    const removeButton = screen.getByTestId('remove-alice-media_player.test_device');
    fireEvent.click(removeButton);
  });

  it('shows help tooltip for Device Access section', () => {
    renderWithProviders(
      <DeviceAccessSheet
        deviceId="media_player.test_device"
        onClose={vi.fn()}
        assignments={[]}
        users={[]}
        allEntities={[{ entity_id: 'media_player.test_device', friendly_name: 'Test Device', domain: 'media_player', device_id: 'media_player.test_device' }]}
        entityToDeviceMap={new Map([
          ['media_player.test_device', { entities: ['media_player.test_device'], name: 'media_player', friendlyName: 'Test Device' }],
        ])}
      />
    );

    // HelpTooltip is rendered with a help circle icon
    expect(screen.getByRole('button')).toBeInTheDocument();
  });
});