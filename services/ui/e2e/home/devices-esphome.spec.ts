import { test, expect as baseExpect, type Page } from '@playwright/test';
import { mockHome } from '../fixtures/homeMocks';
import { expectNoHorizontalOverflow, expectTapTargets, snap } from '../fixtures/layoutChecks';

const expect = baseExpect.configure({ timeout: 15_000 });

test.describe.configure({ timeout: 90_000 });

const ESPHOME_DEVICES = [
  {
    id: 'dev-echo',
    name: 'Kitchen Echo',
    name_by_user: null,
    status: 'online',
    domain: 'esphome',
    area: 'Kitchen',
    area_id: 'kitchen',
    model: 'hassmic.echo-dot-3',
    views: [{ id: 'esphome', domain: 'esphome' }],
  },
  {
    id: 'dev-voice',
    name: 'Desk Satellite',
    name_by_user: null,
    status: 'online',
    domain: 'esphome',
    area: 'Office',
    area_id: 'office',
    model: 'esp32-s3-box',
    views: [{ id: 'esphome', domain: 'esphome' }],
  },
  {
    id: 'dev-sensor',
    name: 'Env Node',
    name_by_user: null,
    status: 'online',
    domain: 'esphome',
    area: 'Garage',
    area_id: 'garage',
    model: 'esp32',
    views: [{ id: 'esphome', domain: 'esphome' }],
  },
];

const ENTITIES: Record<string, Array<Record<string, unknown>>> = {
  'dev-echo': [
    { entity_id: 'assist_satellite.kitchen_echo', domain: 'assist_satellite', name: 'Kitchen Echo', state: { entity_id: 'assist_satellite.kitchen_echo', domain: 'assist_satellite', state: 'idle', attributes: {}, name: 'Kitchen Echo' } },
    { entity_id: 'sensor.kitchen_echo_drop_in', domain: 'sensor', name: 'Kitchen Echo Drop In', state: { entity_id: 'sensor.kitchen_echo_drop_in', domain: 'sensor', state: 'idle', attributes: {}, name: 'Kitchen Echo Drop In' } },
    { entity_id: 'button.kitchen_echo_end_drop_in', domain: 'button', name: 'Kitchen Echo End Drop In', state: { entity_id: 'button.kitchen_echo_end_drop_in', domain: 'button', state: 'unknown', attributes: {}, name: 'Kitchen Echo End Drop In' } },
    { entity_id: 'switch.kitchen_echo_do_not_disturb', domain: 'switch', name: 'Kitchen Echo DND', state: { entity_id: 'switch.kitchen_echo_do_not_disturb', domain: 'switch', state: 'off', attributes: {}, name: 'Kitchen Echo DND' } },
    { entity_id: 'select.kitchen_echo_wake_word', domain: 'select', name: 'Kitchen Echo Wake Word', state: { entity_id: 'select.kitchen_echo_wake_word', domain: 'select', state: 'Okay Nabu', attributes: { options: ['Okay Nabu', 'Hey Jarvis'] }, name: 'Kitchen Echo Wake Word' } },
    { entity_id: 'update.kitchen_echo_firmware', domain: 'update', name: 'Kitchen Echo Firmware', state: { entity_id: 'update.kitchen_echo_firmware', domain: 'update', state: 'on', attributes: { installed_version: '1.0.0', latest_version: '1.1.0' }, name: 'Kitchen Echo Firmware' } },
  ],
  'dev-voice': [
    { entity_id: 'assist_satellite.desk_satellite', domain: 'assist_satellite', name: 'Desk Satellite', state: { entity_id: 'assist_satellite.desk_satellite', domain: 'assist_satellite', state: 'idle', attributes: {}, name: 'Desk Satellite' } },
    { entity_id: 'select.desk_satellite_wake_word', domain: 'select', name: 'Desk Wake Word', state: { entity_id: 'select.desk_satellite_wake_word', domain: 'select', state: 'Okay Nabu', attributes: { options: ['Okay Nabu', 'Hey Mycroft'] }, name: 'Desk Wake Word' } },
    { entity_id: 'switch.desk_satellite_mute', domain: 'switch', name: 'Desk Mute', state: { entity_id: 'switch.desk_satellite_mute', domain: 'switch', state: 'off', attributes: {}, name: 'Desk Mute' } },
  ],
  'dev-sensor': [
    { entity_id: 'sensor.env_temperature', domain: 'sensor', name: 'Env Temperature', state: { entity_id: 'sensor.env_temperature', domain: 'sensor', state: '22.4', attributes: { unit_of_measurement: 'C' }, name: 'Env Temperature' } },
  ],
};

async function openEspHome(page: Page) {
  const mocks = await mockHome(page, 'admin');
  await page.route('**/api/homehub/hardware', (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    return route.fulfill({ json: { devices: ESPHOME_DEVICES, areas: [] } });
  });
  await page.route('**/api/homehub/hardware/*', (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const id = route.request().url().split('/').pop() ?? '';
    const dev = ESPHOME_DEVICES.find((d) => d.id === id);
    if (!dev) return route.fulfill({ status: 404, json: { detail: 'not found' } });
    return route.fulfill({
      json: {
        device_id: dev.id,
        id: dev.id,
        name: dev.name,
        name_by_user: dev.name_by_user,
        domain: dev.domain,
        status: dev.status,
        area: dev.area,
        area_id: dev.area_id,
        model: dev.model,
        entity_list: ENTITIES[dev.id] ?? [],
        views: dev.views,
      },
    });
  });
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto('/devices');
  await expect(page.getByTestId('esphome-devices-count')).toBeVisible();
  const section = page.locator('#devices-esphome');
  await section.scrollIntoViewIfNeeded();
  await expect(section).toBeVisible();
  return { mocks, errors, section };
}

test.describe('Devices: ESPHome devices section', () => {
  test('shows ESPHome devices without horizontal overflow and with tap targets', async ({ page }, info) => {
    const { mocks, errors, section } = await openEspHome(page);

    await expect(section.getByTestId('esphome-device-dev-echo')).toBeVisible();
    await expect(section.getByTestId('esphome-device-dev-voice')).toBeVisible();
    await expect(section.getByTestId('esphome-device-dev-sensor')).toBeVisible();
    await expect(section.getByText('No voice controls reported for this device.')).toBeVisible();

    await expectNoHorizontalOverflow(page);
    await expectTapTargets(section.getByTestId('esphome-device-dev-echo'));
    await expectTapTargets(section.getByTestId('esphome-device-dev-voice'));
    await snap(page, info, 'devices-esphome');

    expect(errors, `page errors: ${errors.join(' | ')}`).toEqual([]);
    expect(mocks.unmocked, `unmocked: ${mocks.unmocked.join(', ')}`).toEqual([]);
  });
});
