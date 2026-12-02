import { describe, expect, it } from 'vitest';
import {
  buildEspHomeDevices,
  espHomeUpdateCount,
  extractEchoFleet,
  isHassmicEchoModel,
  isSafeHttpUrl,
  type EchoState,
  type EspHomeDeviceEntity,
} from '../lib/esphomeDevices';

const hardware = (over: Record<string, unknown> = {}) => ({
  id: 'dev-echo',
  name: 'Kitchen Echo',
  name_by_user: null,
  model: 'hassmic Echo Dot',
  manufacturer: 'Espressif',
  area: 'Kitchen',
  area_id: 'kitchen',
  status: 'online',
  domain: 'esphome',
  ...over,
});

const entity = (entity_id: string, state: string, attributes: Record<string, unknown> = {}): EspHomeDeviceEntity => ({
  entity_id,
  domain: entity_id.split('.', 1)[0] ?? '',
  state,
  attributes,
  name: null,
});

const ECHO_ENTITIES: EspHomeDeviceEntity[] = [
  entity('assist_satellite.kitchen_echo', 'idle'),
  entity('sensor.kitchen_echo_drop_in', 'idle'),
  entity('sensor.kitchen_echo_drop_in_with', 'Dad'),
  entity('button.kitchen_echo_end_drop_in', 'off'),
  entity('input_boolean.kitchen_echo_dnd', 'on'),
  entity('switch.kitchen_echo_microphone', 'off'),
  entity('select.kitchen_echo_wake_word', 'Alexa', { options: ['Alexa', 'Jarvis'] }),
  entity('select.kitchen_echo_wake_word_2', 'Computer', { options: ['Computer', 'Hey Jarvis'] }),
  entity('light.kitchen_echo_light_ring', 'on'),
  entity('sensor.kitchen_echo_web_ui_address', 'http://kitchen-echo.local:28931'),
  entity('update.kitchen_echo_firmware', 'on', { installed_version: '1.4.0', latest_version: '2.0.0' }),
];

describe('buildEspHomeDevices', () => {
  it('detects a hassmic Echo and reads its full control set', () => {
    const [device] = buildEspHomeDevices([hardware()], { 'dev-echo': ECHO_ENTITIES });

    expect(device).toMatchObject({
      deviceId: 'dev-echo',
      name: 'Kitchen Echo',
      isEcho: true,
      node: 'kitchen_echo',
      satelliteEntityId: 'assist_satellite.kitchen_echo',
      dropInEntityId: 'sensor.kitchen_echo_drop_in',
      endDropInEntityId: 'button.kitchen_echo_end_drop_in',
      dropInState: 'idle',
      dropInWith: 'Dad',
      dndEntityId: 'input_boolean.kitchen_echo_dnd',
      dndOn: true,
      muteEntityId: 'switch.kitchen_echo_microphone',
      muted: true,
      wakeWordEntityId: 'select.kitchen_echo_wake_word',
      wakeWord: 'Alexa',
      wakeWordOptions: ['Alexa', 'Jarvis'],
      wakeWord2EntityId: 'select.kitchen_echo_wake_word_2',
      wakeWord2: 'Computer',
      wakeWord2Options: ['Computer', 'Hey Jarvis'],
      lightRingEntityId: 'light.kitchen_echo_light_ring',
      lightRingOn: true,
      webUiUrl: 'http://kitchen-echo.local:28931',
      updateEntityId: 'update.kitchen_echo_firmware',
      updateAvailable: true,
      installedVersion: '1.4.0',
      latestVersion: '2.0.0',
    });
    expect(device.online).toBe(true);
  });

  it('reads Bluetooth speaker entities from the device entity list', () => {
    const [paired] = buildEspHomeDevices(
      [hardware({ id: 'dev-crown', name: 'Crown', model: 'Echo Show Crown' })],
      {
        'dev-crown': [
          entity('sensor.crown_drop_in', 'idle'),
          entity('switch.crown_bluetooth_pairing', 'on'),
          entity('button.crown_bluetooth_disconnect', 'unknown'),
          entity('sensor.crown_bluetooth_device', 'Pixel'),
        ],
      },
    );
    expect(paired).toMatchObject({
      btPairingEntityId: 'switch.crown_bluetooth_pairing',
      btPairingOn: true,
      btDisconnectEntityId: 'button.crown_bluetooth_disconnect',
      btConnectedDevice: 'Pixel',
    });

    const [idle] = buildEspHomeDevices(
      [hardware({ id: 'dev-crown', name: 'Crown', model: 'Echo Show Crown' })],
      {
        'dev-crown': [
          entity('sensor.crown_drop_in', 'idle'),
          entity('switch.crown_bluetooth_pairing', 'off'),
          entity('sensor.crown_bluetooth_device', 'unavailable'),
        ],
      },
    );
    expect(idle).toMatchObject({
      btPairingOn: false,
      btConnectedDevice: null,
      btDisconnectEntityId: null,
    });
  });

  it('treats a plain ESPHome voice satellite as voice, not Echo', () => {
    const [device] = buildEspHomeDevices(
      [hardware({ id: 'dev-voice', name: 'Bedroom Voice', model: 'ESP32-S3-BOX-3' })],
      {
        'dev-voice': [
          entity('assist_satellite.bedroom_voice', 'idle'),
          entity('select.bedroom_voice_wake_word', 'Hey Jarvis', { options: ['Hey Jarvis', 'Alexa'] }),
          entity('switch.bedroom_voice_mute', 'off'),
        ],
      },
    );

    expect(device).toMatchObject({
      name: 'Bedroom Voice',
      isEcho: false,
      node: 'bedroom_voice',
      muteEntityId: 'switch.bedroom_voice_mute',
      muted: false,
      wakeWordEntityId: 'select.bedroom_voice_wake_word',
      wakeWord: 'Hey Jarvis',
      dropInEntityId: null,
      endDropInEntityId: null,
      dndEntityId: null,
      lightRingEntityId: null,
    });
  });

  it('leaves controls null for a non-voice ESPHome device', () => {
    const [device] = buildEspHomeDevices([hardware({ id: 'dev-sensor', name: 'Hall sensor', model: 'ESP32' })], {
      'dev-sensor': [entity('sensor.hall_temperature', '21.5')],
    });

    expect(device).toMatchObject({
      name: 'Hall sensor',
      isEcho: false,
      node: null,
      satelliteEntityId: null,
      dropInEntityId: null,
      endDropInEntityId: null,
      dropInState: 'unknown',
      dropInWith: null,
      dndEntityId: null,
      dndOn: false,
      muteEntityId: null,
      muted: false,
      wakeWordEntityId: null,
      wakeWord: null,
      wakeWordOptions: [],
      wakeWord2EntityId: null,
      wakeWord2: null,
      lightRingEntityId: null,
      webUiUrl: null,
      updateEntityId: null,
      updateAvailable: false,
      installedVersion: null,
      latestVersion: null,
    });
  });

  it('ignores non-ESPHome hardware and counts devices with a real update', () => {
    const devices = buildEspHomeDevices(
      [
        hardware({ id: 'dev-plug', domain: 'esphome', status: 'offline' }),
        hardware({ id: 'dev-view', domain: 'wiz', views: [{ id: 'dev-view-esphome', domain: 'esphome' }] }),
        hardware({ id: 'dev-wiz', domain: 'wiz', model: 'Bulb' }),
      ],
      {
        'dev-plug': [entity('update.plug_firmware', 'on')],
        'dev-view': [entity('update.view_firmware', 'off')],
      },
    );

    expect(devices.map((device) => device.deviceId)).toEqual(['dev-plug', 'dev-view']);
    expect(devices[0].online).toBe(false);
    expect(espHomeUpdateCount(devices)).toBe(1);
  });
});

describe('Echo fleet compatibility', () => {
  const state = (entity_id: string, value: string, attributes?: Record<string, unknown>): EchoState => ({
    entity_id,
    state: value,
    attributes,
  });

  it('still groups states by Echo node for Family calls and the display kiosk', () => {
    const fleet = extractEchoFleet([
      state('sensor.crown_drop_in', 'idle', { friendly_name: 'Crown Drop In' }),
      state('assist_satellite.crown', 'idle', { friendly_name: 'Echo Show Crown' }),
      state('input_boolean.crown_dnd', 'off'),
      state('light.crown_lights', 'off'),
      state('light.living_room', 'on'),
    ]);

    expect(fleet).toHaveLength(1);
    expect(fleet[0]).toMatchObject({
      node: 'crown',
      name: 'Echo Show Crown',
      dropInEntityId: 'sensor.crown_drop_in',
      dndEntityId: 'input_boolean.crown_dnd',
      lightRingEntityId: 'light.crown_lights',
      online: true,
    });
  });

  it('never invents a ghost Echo from a hassmic button', () => {
    const fleet = extractEchoFleet([
      state('sensor.kitchen_drop_in', 'idle', { friendly_name: 'Kitchen Drop In' }),
      state('button.kitchen_end_drop_in', 'off'),
      state('sensor.kitchen_drop_in_with', 'Dad'),
      state('switch.kitchen_microphone', 'off'),
    ]);

    expect(fleet).toHaveLength(1);
    expect(fleet[0]).toMatchObject({
      node: 'kitchen',
      name: 'Kitchen',
      endDropInEntityId: 'button.kitchen_end_drop_in',
      dropInWith: 'Dad',
      muteEntityId: 'switch.kitchen_microphone',
      muted: true,
    });
  });

  it('falls back to the drop-in sensor attribute and reads mute/muted switches', () => {
    const fleet = extractEchoFleet([
      state('sensor.crown_drop_in', 'idle', { drop_in_with: 'Mom' }),
      state('binary_sensor.crown_muted', 'on'),
      state('switch.crown_microphone', 'on'), // on == not muted; the muted switch still wins
    ]);
    expect(fleet[0]).toMatchObject({
      dropInWith: 'Mom', muteEntityId: 'binary_sensor.crown_muted', muted: true,
    });
  });

  it('reads the Bluetooth speaker entities and their real states', () => {
    const fleet = extractEchoFleet([
      state('sensor.crown_drop_in', 'idle'),
      state('switch.crown_bluetooth_pairing', 'on'),
      state('button.crown_bluetooth_disconnect', 'unknown'),
      state('sensor.crown_bluetooth_device', 'Pixel'),
    ]);

    expect(fleet[0]).toMatchObject({
      btPairingEntityId: 'switch.crown_bluetooth_pairing',
      btPairingOn: true,
      btDisconnectEntityId: 'button.crown_bluetooth_disconnect',
      btConnectedDevice: 'Pixel',
    });
  });

  it('accepts only safe http(s) settings addresses', () => {
    expect(isSafeHttpUrl('https://crown.local:28931')).toBe(true);
    expect(isSafeHttpUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeHttpUrl('data:text/html,hi')).toBe(false);
    expect(extractEchoFleet([state('assist_satellite.donut_assist_satellite', 'idle'),
      state('sensor.donut_web_ui_address', 'javascript:alert(1)')])[0].webUiUrl).toBeNull();
  });

  it('only calls hassmic and Echo Dot models Echo', () => {
    expect(isHassmicEchoModel('hassmic Echo Dot')).toBe(true);
    expect(isHassmicEchoModel('echo-dot-assist')).toBe(true);
    expect(isHassmicEchoModel('ESP32-S3-BOX-3')).toBe(false);
    expect(isHassmicEchoModel(null)).toBe(false);
  });
});
