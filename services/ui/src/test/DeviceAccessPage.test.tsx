/**
 * Device-first access overview (/admin/device-access content).
 *
 * Pins the card summaries (Full/Custom/None), opening and closing the device
 * access sheet, the voice-owner vs entity-access explanation, and the orphan
 * grant card that keeps removed-from-hub devices manageable.
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { DeviceAccessPage } from '../components/admin/DeviceAccessPage';
import type { DeviceAssignment, UserProfile } from '../types/api';
import { renderWithProviders } from './render';
import { server } from './setup';

const sheetMock = vi.hoisted(() => ({ users: [] as Array<{ username: string }> }));

vi.mock('../components/admin/DeviceAccessSheet', () => ({
  DeviceAccessSheet: ({
    onClose,
    deviceId,
    users,
  }: {
    onClose: () => void;
    deviceId: string;
    users: Array<{ username: string }>;
  }) => {
    sheetMock.users = users;
    return (
      <div data-testid="device-access-sheet" data-device-id={deviceId}>
        <button onClick={onClose} data-testid="close-sheet">Close</button>
      </div>
    );
  },
}));

let assignments: DeviceAssignment[] = [];
let entities: Array<{ entity_id: string; friendly_name: string; state: string; domain: string; device_id: string | null }> = [];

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
  device_id: deviceId ?? null,
});

const seedServer = () => {
  server.use(
    http.get('/api/users/devices', () => HttpResponse.json(assignments)),
    http.get('/api/dashboard/entities', () => HttpResponse.json({ entities })),
    http.get('/api/admin/hub-devices', () => HttpResponse.json({ devices: [] })),
  );
};

const twoEntityDevice = [
  createEntity('media_player.living_room_speaker', 'media_player.living_room_speaker'),
  createEntity('light.living_room', 'media_player.living_room_speaker'),
];

describe('DeviceAccessPage', () => {
  beforeEach(() => {
    assignments = [];
    entities = [];
    seedServer();
  });

  it('shows loading state when data is being fetched', () => {
    renderWithProviders(<DeviceAccessPage users={[]} />);
    expect(screen.getByText('Loading device access...')).toBeInTheDocument();
  });

  it('shows empty state when no devices are known', async () => {
    renderWithProviders(<DeviceAccessPage users={[]} />);
    expect(await screen.findByText('No devices with entity assignments found.')).toBeInTheDocument();
  });

  it('summarizes full access for one person', async () => {
    assignments = [
      createDeviceAssignment({ device_id: 'media_player.living_room_speaker', username: 'alice' }),
      createDeviceAssignment({ id: 2, device_id: 'light.living_room', username: 'alice' }),
    ];
    entities = twoEntityDevice;
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const summary = await screen.findByTestId('device-access-summary-media_player.living_room_speaker');
    expect(summary).toHaveTextContent('Full access: 1 person');
  });

  it('summarizes full access for multiple people', async () => {
    assignments = [
      createDeviceAssignment({ device_id: 'media_player.living_room_speaker', username: 'alice' }),
      createDeviceAssignment({ id: 2, device_id: 'light.living_room', username: 'alice' }),
      createDeviceAssignment({ id: 3, device_id: 'media_player.living_room_speaker', username: 'bob' }),
      createDeviceAssignment({ id: 4, device_id: 'light.living_room', username: 'bob' }),
    ];
    entities = twoEntityDevice;
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const summary = await screen.findByTestId('device-access-summary-media_player.living_room_speaker');
    expect(summary).toHaveTextContent('Full access: 2 people');
  });

  it('summarizes a custom (partial) grant as people and entity coverage', async () => {
    assignments = [createDeviceAssignment({ device_id: 'light.living_room', username: 'alice' })];
    entities = twoEntityDevice;
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const summary = await screen.findByTestId('device-access-summary-media_player.living_room_speaker');
    expect(summary).toHaveTextContent('Custom: 1 person / 1 of 2 entities');
  });

  it('summarizes a device nobody can use as None', async () => {
    entities = twoEntityDevice;
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const summary = await screen.findByTestId('device-access-summary-media_player.living_room_speaker');
    expect(summary).toHaveTextContent('None');
  });

  it('ignores revoked grants in the summary', async () => {
    assignments = [
      createDeviceAssignment({ device_id: 'media_player.living_room_speaker', username: 'alice', revoked: true }),
      createDeviceAssignment({ id: 2, device_id: 'light.living_room', username: 'alice', revoked: true }),
    ];
    entities = twoEntityDevice;
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const summary = await screen.findByTestId('device-access-summary-media_player.living_room_speaker');
    expect(summary).toHaveTextContent('None');
  });

  it('shows the entity count on each card', async () => {
    entities = twoEntityDevice;
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    const card = await screen.findByTestId('device-access-card-media_player.living_room_speaker');
    expect(card).toHaveTextContent('Entities: 2');
  });

  it('opens the device access sheet from a device card and closes it', async () => {
    entities = twoEntityDevice;
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    fireEvent.click(await screen.findByTestId('open-access-sheet-media_player.living_room_speaker'));

    const sheet = await screen.findByTestId('device-access-sheet');
    expect(sheet).toHaveAttribute('data-device-id', 'media_player.living_room_speaker');

    fireEvent.click(screen.getByTestId('close-sheet'));
    await waitFor(() => expect(screen.queryByTestId('device-access-sheet')).not.toBeInTheDocument());
  });

  it('keeps a card for grants whose entity the hub no longer reports', async () => {
    assignments = [createDeviceAssignment({ device_id: 'media_player.gone_away', username: 'alice' })];
    entities = [];
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    expect(await screen.findByTestId('device-access-card-media_player.gone_away')).toBeInTheDocument();
    expect(screen.getByTestId('device-id-media_player.gone_away')).toHaveTextContent('media_player.gone_away');
  });

  it('explains device access vs the hub (voice satellite) owner', async () => {
    entities = twoEntityDevice;
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    expect(await screen.findByText('Device access vs. Hub owner')).toBeInTheDocument();
    expect(screen.getByText(/voice satellites, speakers, TVs/)).toBeInTheDocument();
    expect(screen.getByText(/only control voice identity, fallback answers, and the device's room/i)).toBeInTheDocument();
  });

  it('explains that entity protection takes precedence', async () => {
    entities = twoEntityDevice;
    seedServer();

    renderWithProviders(<DeviceAccessPage users={[]} />);

    expect(await screen.findByText('Entity Protection takes precedence')).toBeInTheDocument();
  });

  it('refetches assignments when Refresh is clicked', async () => {
    entities = twoEntityDevice;
    let fetchCount = 0;
    server.use(
      http.get('/api/users/devices', () => {
        fetchCount++;
        return HttpResponse.json(assignments);
      }),
    );

    renderWithProviders(<DeviceAccessPage users={[]} />);

    await screen.findByTestId('device-access-summary-media_player.living_room_speaker');
    expect(fetchCount).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: /refresh device access/i }));

    await waitFor(() => expect(fetchCount).toBe(2));
  });

  it('filters system and test accounts out of the grantable people', async () => {
    entities = twoEntityDevice;
    seedServer();
    const users: UserProfile[] = [
      createUser({ username: 'alice' }),
      createUser({ id: 2, username: 'jarvis', is_system_default: true }),
      createUser({ id: 3, username: 'probe', is_test_account: true }),
    ];
    renderWithProviders(<DeviceAccessPage users={users} />);

    fireEvent.click(await screen.findByTestId('open-access-sheet-media_player.living_room_speaker'));
    await screen.findByTestId('device-access-sheet');

    expect(sheetMock.users.map((u) => u.username)).toEqual(['alice']);
  });
});