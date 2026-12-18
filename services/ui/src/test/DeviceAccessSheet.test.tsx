/**
 * Per-device access sheet.
 *
 * Pins the device-first contract: one action grants FULL device access to
 * every selected person (one existing per-entity assignment call per entity),
 * entity-level limiting is an optional exception picker, already-granted
 * people are disabled, partial bulk failures are surfaced, and the hub voice
 * satellite owner stays a separate, clearly explained concept.
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import type { ComponentProps } from 'react';
import { screen, fireEvent, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import toast from 'react-hot-toast';
import { DeviceAccessSheet } from '../components/admin/DeviceAccessSheet';
import type { DeviceAssignment, HubDevice, UserProfile } from '../types/api';
import type { DeviceSourceEntity } from '../lib/entityDevices';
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

const createEntity = (entityId: string, deviceId: string, name?: string): DeviceSourceEntity => ({
  entity_id: entityId,
  name: name ?? entityId.replace('.', ' ').replace(/_/g, ' '),
  domain: entityId.split('.')[0],
  device_id: deviceId,
});

const createHubDevice = (overrides: Partial<HubDevice> = {}): HubDevice => ({
  device_key: 'voice-lr',
  hardware_id: 'hw-1',
  hub_device_id: null,
  kind: 'voice_satellite',
  label: 'Living Room Satellite',
  entity_ids: ['media_player.living_room_speaker'],
  owner_username: 'alice',
  owner_name: 'Alice',
  assignment: 'person',
  room: 'Living Room',
  hub_area: 'Living Room',
  manufacturer: null,
  model: null,
  last_seen_at: null,
  archived_at: null,
  ...overrides,
});

const DEVICE = 'media_player.living_room_speaker';
const DEVICE_ENTITIES = [DEVICE, 'light.living_room'];

let grantCalls: Array<{ username: string; device_id: string }> = [];
let deleteCalls: Array<{ deviceId: string; username: string | null }> = [];
let failEntities: Set<string> = new Set();

const seedServer = () => {
  grantCalls = [];
  deleteCalls = [];
  failEntities = new Set();
  server.use(
    http.post('/api/users/devices', async ({ request }) => {
      const body = (await request.json()) as { username: string; device_id: string };
      grantCalls.push(body);
      if (failEntities.has(body.device_id)) {
        return new HttpResponse(null, { status: 500 });
      }
      return HttpResponse.json({ id: grantCalls.length, user_id: 1, revoked: false, ...body });
    }),
    http.delete('/api/devices/:deviceId', ({ request, params }) => {
      const username = new URL(request.url).searchParams.get('username');
      deleteCalls.push({ deviceId: String(params.deviceId), username });
      return HttpResponse.json({ status: 'SUCCESS' });
    }),
  );
};

const renderSheet = (overrides: Partial<ComponentProps<typeof DeviceAccessSheet>> = {}) =>
  renderWithProviders(
    <DeviceAccessSheet
      deviceId={DEVICE}
      deviceName="Living Room Speaker"
      deviceEntities={DEVICE_ENTITIES}
      entities={[
        createEntity(DEVICE, DEVICE),
        createEntity('light.living_room', DEVICE, 'Living Room Light'),
      ]}
      assignments={[]}
      users={[createUser({ username: 'alice', display_name: 'Alice' }), createUser({ id: 2, username: 'bob', display_name: 'Bob' })]}
      hubDevices={[]}
      onClose={vi.fn()}
      {...overrides}
    />,
  );

/** All DEVICE_ENTITIES granted to one person. */
const fullGrantsFor = (username: string): DeviceAssignment[] =>
  DEVICE_ENTITIES.map((entityId, index) =>
    createDeviceAssignment({ id: index + 1, device_id: entityId, username }),
  );

describe('DeviceAccessSheet', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    seedServer();
  });

  it('shows the device and what it covers', () => {
    renderSheet();
    expect(screen.getByText('Device')).toBeInTheDocument();
    // The device id appears in the info block and again in the covered list.
    expect(screen.getAllByText(DEVICE).length).toBeGreaterThanOrEqual(1);
    // "Covers 2 entities" appears in the info block and the exceptions intro.
    expect(screen.getAllByText(/Covers 2 entities/).length).toBeGreaterThanOrEqual(1);
  });

  it('explains the hub voice satellite owner separately from entity access', () => {
    renderSheet({ hubDevices: [createHubDevice()] });

    const section = screen.getByTestId('hub-owner-section');
    expect(section).toHaveTextContent(/@alice is this Living Room Satellite owner/);
    expect(section).toHaveTextContent(
      /only controls voice identity, fallback answers, and the device's room - not entity access/,
    );
  });

  it('does not show a hub owner section when the device has no hub device', () => {
    renderSheet();
    expect(screen.queryByTestId('hub-owner-section')).not.toBeInTheDocument();
  });

  it('lists people with full access and marks them in the picker as already granted', () => {
    renderSheet({ assignments: fullGrantsFor('alice') });

    // Once in the access list, once in the grant picker.
    expect(screen.getAllByText('@alice').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/Full access - all 2 entities/)).toBeInTheDocument();

    const checkbox = screen.getByTestId('person-checkbox-alice');
    expect(checkbox).toBeDisabled();
    expect(checkbox).toBeChecked();
    expect(screen.getByText('Already has full access')).toBeInTheDocument();
  });

  it('summarizes a custom person and offers promote, limit and remove', () => {
    renderSheet({
      assignments: [createDeviceAssignment({ device_id: 'light.living_room', username: 'alice' })],
    });

    expect(screen.getAllByText('@alice').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('Custom - 1 of 2 entities')).toBeInTheDocument();
    expect(screen.getByTestId('promote-alice')).toBeInTheDocument();
    expect(screen.getByTestId('limit-alice')).toBeInTheDocument();
    expect(screen.getByTestId(`remove-alice-${DEVICE}`)).toBeInTheDocument();
  });

  it('grants full device access to multiple selected people in one action', async () => {
    renderSheet();

    fireEvent.click(screen.getByTestId('person-checkbox-alice'));
    fireEvent.click(screen.getByTestId('person-checkbox-bob'));
    fireEvent.click(screen.getByTestId('grant-full-access'));

    await waitFor(() => expect(grantCalls).toHaveLength(4));
    expect(grantCalls).toEqual(
      expect.arrayContaining([
        { username: 'alice', device_id: DEVICE },
        { username: 'alice', device_id: 'light.living_room' },
        { username: 'bob', device_id: DEVICE },
        { username: 'bob', device_id: 'light.living_room' },
      ]),
    );
    expect(toast.success).toHaveBeenCalledWith('Granted full device access to 2 people.');
  });

  it('filters the people list by search text', () => {
    renderSheet();
    fireEvent.change(screen.getByTestId('people-search'), { target: { value: 'ali' } });
    expect(screen.getByTestId('person-checkbox-alice')).toBeInTheDocument();
    expect(screen.queryByTestId('person-checkbox-bob')).not.toBeInTheDocument();
  });

  it('selects only selectable people with Select all and clears with Clear', () => {
    renderSheet({ assignments: fullGrantsFor('alice') });

    // alice already has full access, so Select all only takes bob.
    fireEvent.click(screen.getByTestId('select-all-people'));
    expect(screen.getByTestId('grant-full-access')).toHaveTextContent('(1)');

    fireEvent.click(screen.getByTestId('clear-people-selection'));
    expect(screen.getByTestId('grant-full-access')).toBeDisabled();
  });

  it('promotes a custom person to full by granting only the missing entities', async () => {
    renderSheet({
      assignments: [createDeviceAssignment({ device_id: 'light.living_room', username: 'alice' })],
    });

    fireEvent.click(screen.getByTestId('promote-alice'));

    await waitFor(() => expect(grantCalls).toHaveLength(1));
    expect(grantCalls).toEqual([{ username: 'alice', device_id: DEVICE }]);
    expect(toast.success).toHaveBeenCalledWith('Promoted @alice to full device access.');
  });

  it('removes a person by deleting one grant per held entity after confirming', async () => {
    renderSheet({ assignments: fullGrantsFor('alice') });

    fireEvent.click(screen.getByTestId(`remove-alice-${DEVICE}`));

    await waitFor(() => expect(deleteCalls).toHaveLength(2));
    expect(deleteCalls).toEqual(
      expect.arrayContaining([
        { deviceId: DEVICE, username: 'alice' },
        { deviceId: 'light.living_room', username: 'alice' },
      ]),
    );
    expect(toast.success).toHaveBeenCalledWith('Removed device access for @alice.');
  });

  it('limits a full user to a subset through the entity picker', async () => {
    renderSheet({ assignments: fullGrantsFor('alice') });

    // Open the picker pre-loaded with alice's current grants.
    fireEvent.click(screen.getByTestId('limit-alice'));
    expect(screen.getByText(/Limit @alice to specific entities/)).toBeInTheDocument();
    expect(screen.getByTestId(`entity-checkbox-${DEVICE}`)).toBeChecked();
    expect(screen.getByTestId('entity-checkbox-light.living_room')).toBeChecked();

    // Drop one entity and apply: only that grant is deleted.
    fireEvent.click(screen.getByTestId('entity-checkbox-light.living_room'));
    fireEvent.click(screen.getByTestId('apply-entity-exceptions'));

    await waitFor(() => expect(deleteCalls).toHaveLength(1));
    expect(deleteCalls).toEqual([{ deviceId: 'light.living_room', username: 'alice' }]);
    expect(grantCalls).toHaveLength(0);
  });

  it('grants an entity subset to a person with no access via the person picker', async () => {
    renderSheet();

    fireEvent.click(screen.getByTestId('limit-specific-entities'));
    fireEvent.change(screen.getByTestId('exception-person-select'), { target: { value: 'bob' } });

    fireEvent.click(screen.getByTestId('entity-checkbox-light.living_room'));
    fireEvent.click(screen.getByTestId('apply-entity-exceptions'));

    await waitFor(() => expect(grantCalls).toHaveLength(1));
    expect(grantCalls).toEqual([{ username: 'bob', device_id: 'light.living_room' }]);
    expect(toast.success).toHaveBeenCalledWith('Updated entity access for @bob.');
  });

  it('collapses the entity list on large devices and expands on demand', () => {
    const bigEntities = Array.from({ length: 10 }, (_, i) => `light.kitchen_${i}`);
    renderSheet({
      deviceEntities: bigEntities,
      entities: bigEntities.map((entityId) => createEntity(entityId, 'media_player.big')),
    });

    const list = screen.getByTestId('covered-entities-list');
    expect(list.children).toHaveLength(8);
    const toggle = screen.getByTestId('covered-entities-toggle');
    expect(toggle).toHaveTextContent('Show all 10');

    fireEvent.click(toggle);
    expect(screen.getByTestId('covered-entities-list').children).toHaveLength(10);
    expect(screen.getByTestId('covered-entities-toggle')).toHaveTextContent('Show less');
  });

  it('searches entities in the picker and selects only the filtered set', async () => {
    renderSheet();

    fireEvent.click(screen.getByTestId('limit-specific-entities'));
    fireEvent.change(screen.getByTestId('exception-person-select'), { target: { value: 'bob' } });

    fireEvent.change(screen.getByTestId('entity-picker-search'), { target: { value: 'light' } });
    expect(screen.queryByTestId(`entity-checkbox-${DEVICE}`)).not.toBeInTheDocument();
    expect(screen.getByTestId('entity-checkbox-light.living_room')).toBeInTheDocument();

    // Select all applies to the filtered (searched) set only.
    fireEvent.click(screen.getByTestId('entity-select-all'));
    fireEvent.click(screen.getByTestId('apply-entity-exceptions'));

    await waitFor(() => expect(grantCalls).toHaveLength(1));
    expect(grantCalls).toEqual([{ username: 'bob', device_id: 'light.living_room' }]);
  });

  it('filters entities by area name in the picker', async () => {
    renderSheet({
      entities: [
        { ...createEntity(DEVICE, DEVICE), area_id: 'guest_room' },
        { ...createEntity('light.living_room', DEVICE, 'Living Room Light'), area_id: 'hall' },
      ],
      areaNames: { guest_room: 'Guest Room', hall: 'Hall' },
    });

    fireEvent.click(screen.getByTestId('limit-specific-entities'));
    fireEvent.change(screen.getByTestId('exception-person-select'), { target: { value: 'bob' } });

    fireEvent.change(screen.getByTestId('entity-picker-search'), { target: { value: 'guest' } });
    expect(screen.getByTestId(`entity-checkbox-${DEVICE}`)).toBeInTheDocument();
    expect(screen.queryByTestId('entity-checkbox-light.living_room')).not.toBeInTheDocument();
  });

  it('surfaces partial bulk failures instead of a clean success', async () => {
    seedServer();
    // seedServer resets the failure set, so arm it afterwards.
    failEntities = new Set(['light.living_room']);
    renderSheet();

    fireEvent.click(screen.getByTestId('person-checkbox-alice'));
    fireEvent.click(screen.getByTestId('grant-full-access'));

    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(toast.error).toHaveBeenCalledWith(
      expect.stringContaining('1 of 2 request(s) failed'),
    );
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('closes through the dialog close button', () => {
    const onClose = vi.fn();
    renderSheet({ onClose });
    fireEvent.click(screen.getByRole('button', { name: 'Close dialog' }));
    expect(onClose).toHaveBeenCalled();
  });
});