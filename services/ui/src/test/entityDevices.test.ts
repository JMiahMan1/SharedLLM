/**
 * Device grouping and full/custom classification helpers behind the
 * device-first access page. Pure logic: no rendering, no network.
 */
import { describe, it, expect } from 'vitest';
import {
  buildDeviceGroups,
  classifyDevicePeople,
  coveredEntityCount,
  deviceSummaryText,
  entityMatchesSearch,
  getFriendlyName,
} from '../lib/entityDevices';

describe('buildDeviceGroups', () => {
  it('groups entities by device_id and keeps order', () => {
    const groups = buildDeviceGroups([
      { entity_id: 'media_player.lr', device_id: 'media_player.lr', name: 'Living Room' },
      { entity_id: 'light.lr', device_id: 'media_player.lr' },
      { entity_id: 'switch.kitchen', device_id: 'switch.kitchen', name: 'Kitchen' },
    ]);
    expect([...groups.keys()]).toEqual(['media_player.lr', 'switch.kitchen']);
    expect(groups.get('media_player.lr')?.entityIds).toEqual(['media_player.lr', 'light.lr']);
    expect(groups.get('media_player.lr')?.name).toBe('Living Room');
  });

  it('lets entities without a device_id stand alone under their own key', () => {
    const groups = buildDeviceGroups([{ entity_id: 'input_text.guest', device_id: null }]);
    expect([...groups.keys()]).toEqual(['input_text.guest']);
    expect(groups.get('input_text.guest')?.entityIds).toEqual(['input_text.guest']);
  });
});

describe('classifyDevicePeople', () => {
  const entities = ['media_player.lr', 'light.lr'];
  const grant = (device_id: string, username: string, revoked = false) => ({
    device_id,
    username,
    revoked,
  });

  it('calls a person full when they hold every entity of the device', () => {
    const summary = classifyDevicePeople(
      [grant('media_player.lr', 'alice'), grant('light.lr', 'alice')],
      entities,
    );
    expect(summary.fullUsers).toEqual(['alice']);
    expect(summary.customUsers).toEqual([]);
  });

  it('calls a person custom when they hold only a subset', () => {
    const summary = classifyDevicePeople([grant('light.lr', 'alice')], entities);
    expect(summary.fullUsers).toEqual([]);
    expect(summary.customUsers).toEqual([{ username: 'alice', granted: ['light.lr'] }]);
  });

  it('ignores revoked grants and grants outside the device', () => {
    const summary = classifyDevicePeople(
      [
        grant('media_player.lr', 'alice', true),
        grant('light.lr', 'alice', true),
        grant('sensor.away', 'bob'),
      ],
      entities,
    );
    expect(summary).toEqual({ fullUsers: [], customUsers: [] });
  });

  it('sorts people deterministically', () => {
    const summary = classifyDevicePeople(
      [
        grant('media_player.lr', 'zoe'),
        grant('light.lr', 'zoe'),
        grant('media_player.lr', 'adam'),
        grant('light.lr', 'adam'),
      ],
      entities,
    );
    expect(summary.fullUsers).toEqual(['adam', 'zoe']);
  });
});

describe('coveredEntityCount', () => {
  it('counts distinct entities covered by custom grants', () => {
    expect(
      coveredEntityCount([
        { username: 'alice', granted: ['light.lr', 'switch.kitchen'] },
        { username: 'bob', granted: ['light.lr'] },
      ]),
    ).toBe(2);
  });
});

describe('deviceSummaryText', () => {
  it('reads None when nobody has access', () => {
    expect(deviceSummaryText({ fullUsers: [], customUsers: [] }, 3)).toBe('None');
  });

  it('reads full access with a singular person', () => {
    expect(deviceSummaryText({ fullUsers: ['alice'], customUsers: [] }, 2)).toBe('Full access: 1 person');
  });

  it('combines full and custom summaries with entity coverage', () => {
    expect(
      deviceSummaryText(
        { fullUsers: ['alice', 'bob'], customUsers: [{ username: 'cara', granted: ['light.lr'] }] },
        4,
      ),
    ).toBe('Full access: 2 people; Custom: 1 person / 1 of 4 entities');
  });
});

describe('getFriendlyName', () => {
  it('prefers the entity name and falls back to the id', () => {
    const entities = [{ entity_id: 'light.lr', name: 'Living Room Light' }];
    expect(getFriendlyName('light.lr', entities)).toBe('Living Room Light');
    expect(getFriendlyName('light.unknown', entities)).toBe('light.unknown');
  });
});

describe('entityMatchesSearch', () => {
  const entities = [
    { entity_id: 'light.x', name: 'Hall Sconce', area_id: 'hall' },
    { entity_id: 'switch.y', area_id: null },
  ];
  const areaNames = { hall: 'Hall' };

  it('matches an empty needle against everything', () => {
    expect(entityMatchesSearch('light.x', entities, areaNames, '  ')).toBe(true);
  });

  it('matches entity_id, friendly name, and area name', () => {
    expect(entityMatchesSearch('light.x', entities, areaNames, 'light')).toBe(true);
    expect(entityMatchesSearch('light.x', entities, areaNames, 'sconce')).toBe(true);
    expect(entityMatchesSearch('light.x', entities, areaNames, 'hall')).toBe(true);
    expect(entityMatchesSearch('switch.y', entities, areaNames, 'hall')).toBe(false);
  });
});