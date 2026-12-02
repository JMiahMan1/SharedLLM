import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import EspHomeDevicesPanel from '../components/devices/EspHomeDevicesPanel';
import type { EspHomeDeviceSummary } from '../lib/esphomeDevices';
import { server } from './setup';

interface HaServiceCall {
  domain: string;
  service: string;
  entity_id: string;
  service_data?: Record<string, unknown> | null;
}

const hardware = (over: Record<string, unknown>) => ({
  id: 'dev-echo',
  name: 'Kitchen Echo',
  original_name: null,
  name_by_user: null,
  manufacturer: 'Espressif',
  model: 'hassmic Echo Dot',
  model_id: null,
  sw_version: null,
  hw_version: null,
  serial_number: null,
  area_id: 'kitchen',
  area: 'Kitchen',
  domain: 'esphome',
  label: 'ESPHome',
  entry_id: 'e-echo',
  entry_title: 'Kitchen Echo',
  entry_state: 'loaded',
  entry_reason: null,
  connections: [],
  configuration_url: null,
  via_device_id: null,
  via_device_name: null,
  disabled_by: null,
  entities: 0,
  unavailable: 0,
  status: 'online',
  last_seen: null,
  abilities: [],
  ...over,
});

const HARDWARE = [
  hardware({}),
  hardware({ id: 'dev-voice', name: 'Bedroom Voice', model: 'ESP32-S3-BOX-3', area_id: 'bedroom', area: 'Bedroom' }),
  hardware({ id: 'dev-sensor', name: 'Hall sensor', model: 'ESP32', area_id: null, area: null }),
];

const entity = (entity_id: string, state: string, attributes: Record<string, unknown> = {}) => ({
  entity_id,
  domain: entity_id.split('.', 1)[0] ?? '',
  platform: 'esphome',
  name: entity_id,
  name_by_user: null,
  original_name: null,
  entity_category: null,
  disabled_by: null,
  hidden_by: null,
  area_id: null,
  icon: null,
  capabilities: null,
  labels: [],
  state: { state, attributes },
});

const ECHO_ENTITIES = [
  entity('assist_satellite.kitchen_echo', 'idle'),
  entity('sensor.kitchen_echo_drop_in', 'idle'),
  entity('button.kitchen_echo_end_drop_in', 'off'),
  entity('input_boolean.kitchen_echo_dnd', 'on'),
  entity('switch.kitchen_echo_microphone', 'off'),
  entity('select.kitchen_echo_wake_word', 'Alexa', { options: ['Alexa', 'Jarvis'] }),
  entity('light.kitchen_echo_light_ring', 'on'),
  entity('sensor.kitchen_echo_web_ui_address', 'http://kitchen-echo.local:28931'),
  entity('update.kitchen_echo_firmware', 'on', { installed_version: '1.4.0', latest_version: '2.0.0' }),
];

const VOICE_ENTITIES = [
  entity('assist_satellite.bedroom_voice', 'idle'),
  entity('select.bedroom_voice_wake_word', 'Hey Jarvis', { options: ['Hey Jarvis', 'Alexa'] }),
  entity('switch.bedroom_voice_mute', 'off'),
  entity('update.bedroom_voice_firmware', 'on', { installed_version: '1.0.0', latest_version: '1.1.0' }),
];

const SENSOR_ENTITIES = [entity('sensor.hall_temperature', '21.5')];

const details: Record<string, unknown[]> = {
  'dev-echo': ECHO_ENTITIES,
  'dev-voice': VOICE_ENTITIES,
  'dev-sensor': SENSOR_ENTITIES,
};

function detail(id: string, entityList: unknown[] = details[id] ?? []) {
  const base = HARDWARE.find((device) => device.id === id) ?? HARDWARE[0];
  return { ...base, entity_list: entityList, children: [], entry: null };
}

function useHardware(overrides: { devices?: unknown[]; details?: Record<string, unknown[]> } = {}) {
  const devices = overrides.devices ?? HARDWARE;
  const entityLists = overrides.details ?? details;
  server.use(
    http.get('/api/homehub/hardware', () => HttpResponse.json({ devices, areas: [] })),
    http.get('/api/homehub/hardware/:id', ({ params }) => HttpResponse.json(
      detail(String(params.id), entityLists[String(params.id)]),
    )),
  );
}

function renderPanel(onDropIn?: (device: EspHomeDeviceSummary) => void | Promise<void>) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(client, 'invalidateQueries');
  const result = render(
    <QueryClientProvider client={client}>
      <EspHomeDevicesPanel onDropIn={onDropIn} />
    </QueryClientProvider>,
  );
  return { ...result, client, invalidate };
}

async function captureHaServices(): Promise<HaServiceCall[]> {
  const calls: HaServiceCall[] = [];
  server.use(
    http.post('/execute/ha_service', async ({ request }) => {
      calls.push((await request.json()) as HaServiceCall);
      return HttpResponse.json({ status: 'SUCCESS' });
    }),
  );
  return calls;
}

beforeEach(() => {
  useHardware();
});

describe('EspHomeDevicesPanel', () => {
  it('lists every ESPHome device and labels only hassmic models Echo', async () => {
    renderPanel(vi.fn(async () => {}));

    expect(await screen.findByTestId('esphome-device-dev-echo')).toBeInTheDocument();
    expect(screen.getByTestId('esphome-device-dev-voice')).toBeInTheDocument();
    expect(screen.getByTestId('esphome-device-dev-sensor')).toBeInTheDocument();
    expect(screen.getByTestId('esphome-devices-count')).toHaveTextContent('3 devices');

    const echo = screen.getByTestId('esphome-device-dev-echo');
    const voice = screen.getByTestId('esphome-device-dev-voice');
    expect(within(echo).getByText('Echo')).toBeInTheDocument();
    expect(within(voice).queryByText('Echo')).not.toBeInTheDocument();
    expect(within(voice).getByRole('combobox', { name: 'Wake word for Bedroom Voice' })).toBeInTheDocument();
    expect(within(voice).queryByRole('button', { name: /Drop In/ })).not.toBeInTheDocument();
    expect(within(screen.getByTestId('esphome-device-dev-sensor'))
      .getByText('No voice controls reported for this device.')).toBeInTheDocument();
  });

  it('toggles Do Not Disturb, mute and the light ring through the hub', async () => {
    const user = userEvent.setup();
    const calls = await captureHaServices();
    renderPanel();

    const dnd = await screen.findByRole('switch', { name: 'Do Not Disturb for Kitchen Echo' });
    expect(dnd).toHaveAttribute('aria-checked', 'true');
    await user.click(dnd);
    expect(dnd).toHaveAttribute('aria-checked', 'false');
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'input_boolean', service: 'turn_off', entity_id: 'input_boolean.kitchen_echo_dnd',
    })));

    const mute = screen.getByRole('switch', { name: 'Mute for Kitchen Echo' });
    expect(mute).toHaveAttribute('aria-checked', 'true');
    await user.click(mute);
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'switch', service: 'turn_on', entity_id: 'switch.kitchen_echo_microphone',
    })));

    const ring = screen.getByRole('switch', { name: 'Light ring for Kitchen Echo' });
    expect(ring).toHaveAttribute('aria-checked', 'true');
    await user.click(ring);
    expect(ring).toHaveAttribute('aria-checked', 'false');
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'light', service: 'turn_off', entity_id: 'light.kitchen_echo_light_ring',
    })));
  });

  it('starts Drop-In through the callback and ends it with the hassmic button', async () => {
    const user = userEvent.setup();
    const calls = await captureHaServices();
    const onDropIn = vi.fn<(device: EspHomeDeviceSummary) => Promise<void>>(async () => {});
    renderPanel(onDropIn);

    await user.click(await screen.findByRole('button', { name: 'Drop In on Kitchen Echo' }));
    await waitFor(() => expect(onDropIn).toHaveBeenCalledWith(expect.objectContaining({ node: 'kitchen_echo' })));
    expect(calls).toHaveLength(0);

    const connected = ECHO_ENTITIES.map((entry) => (
      entry.entity_id === 'sensor.kitchen_echo_drop_in' ? { ...entry, state: { state: 'connected', attributes: {} } } : entry
    ));
    useHardware({ details: { ...details, 'dev-echo': connected } });
    renderPanel();
    expect(await screen.findByRole('button', { name: 'End Drop In on Kitchen Echo' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'End Drop In on Kitchen Echo' }));
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'button', service: 'press', entity_id: 'button.kitchen_echo_end_drop_in',
    })));
  });

  it('starts Drop-In with the ESPHome service and ends it with the hassmic button', async () => {
    const user = userEvent.setup();
    const calls = await captureHaServices();
    renderPanel();

    await user.click(await screen.findByRole('button', { name: 'Drop In on Kitchen Echo' }));
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'esphome',
      service: 'kitchen_echo_drop_in',
      entity_id: 'sensor.kitchen_echo_drop_in',
      service_data: { target: 'kitchen_echo' },
    })));
    expect(calls.some((call) => call.domain === 'hassmic')).toBe(false);

    const connected = ECHO_ENTITIES.map((entry) => (
      entry.entity_id === 'sensor.kitchen_echo_drop_in' ? { ...entry, state: { state: 'connected', attributes: {} } } : entry
    ));
    useHardware({ details: { ...details, 'dev-echo': connected } });
    renderPanel();

    await user.click(await screen.findByRole('button', { name: 'End Drop In on Kitchen Echo' }));
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'button', service: 'press', entity_id: 'button.kitchen_echo_end_drop_in',
    })));
  });

  it('names the missing end_drop_in button instead of hiding it', async () => {
    const user = userEvent.setup();
    const calls = await captureHaServices();
    const connected = ECHO_ENTITIES
      .filter((entry) => entry.entity_id !== 'button.kitchen_echo_end_drop_in')
      .map((entry) => (entry.entity_id === 'sensor.kitchen_echo_drop_in'
        ? { ...entry, state: { state: 'connected', attributes: {} } }
        : entry));
    useHardware({ details: { ...details, 'dev-echo': connected } });
    renderPanel();

    const echo = await screen.findByTestId('esphome-device-dev-echo');
    expect(within(echo).getByText('Drop-In connected')).toBeInTheDocument();
    await user.click(within(echo).getByRole('button', { name: 'End Drop In on Kitchen Echo' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Home Hub has no end_drop_in button entity for Kitchen Echo (node kitchen_echo). Publish button.kitchen_echo_end_drop_in to end Drop-In.',
    );
    expect(calls).toHaveLength(0);
  });

  it('changes the wake word immediately', async () => {
    const user = userEvent.setup();
    const calls = await captureHaServices();
    renderPanel();

    const select = await screen.findByRole('combobox', { name: 'Wake word for Kitchen Echo' }) as HTMLSelectElement;
    expect(select.value).toBe('Alexa');
    await user.selectOptions(select, 'Jarvis');
    expect(select.value).toBe('Jarvis');
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'select', service: 'select_option', entity_id: 'select.kitchen_echo_wake_word',
      service_data: { option: 'Jarvis' },
    })));
  });

  it('shows firmware versions, installs an update and queues every update', async () => {
    const user = userEvent.setup();
    const calls = await captureHaServices();
    server.use(http.post('/api/homehub/echo_ota/update_all', () => HttpResponse.json({ queued: 2 })));
    renderPanel();

    const echo = await screen.findByTestId('esphome-device-dev-echo');
    expect(within(echo).getByText('Update available')).toBeInTheDocument();
    expect(within(echo).getByText('Installed: 1.4.0')).toBeInTheDocument();
    expect(within(echo).getByText('Latest: 2.0.0')).toBeInTheDocument();

    await user.click(within(echo).getByRole('button', { name: 'Install firmware update for Kitchen Echo' }));
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'update', service: 'install', entity_id: 'update.kitchen_echo_firmware',
    })));

    await user.click(screen.getByRole('button', { name: 'Update all' }));
    await waitFor(() => expect(calls).toHaveLength(1));
  });

  it('accepts only http(s) URLs for the settings link and blocks javascript:', async () => {
    const entities = ECHO_ENTITIES.map((entry) => (entry.entity_id === 'sensor.kitchen_echo_web_ui_address'
      ? { ...entry, state: { state: 'javascript:alert(1)', attributes: {} } }
      : entry));
    useHardware({ details: { ...details, 'dev-echo': entities } });
    renderPanel();

    const echo = await screen.findByTestId('esphome-device-dev-echo');
    expect(within(echo).queryByRole('link', { name: 'Echo Settings' })).not.toBeInTheDocument();
    expect(within(echo).getByText(/not a safe http\(s\) address/i)).toBeInTheDocument();
  });

  it('invalidates the hardware and every device detail after every control action', async () => {
    const user = userEvent.setup();
    await captureHaServices();
    const { invalidate } = renderPanel();
    const echo = await screen.findByTestId('esphome-device-dev-echo');
    const rootRefreshes = () => invalidate.mock.calls.filter(
      ([filters]) => JSON.stringify(filters?.queryKey) === JSON.stringify(['homehub-hardware']),
    ).length;

    await user.click(within(echo).getByRole('switch', { name: 'Do Not Disturb for Kitchen Echo' }));
    await waitFor(() => expect(rootRefreshes()).toBe(1));

    await user.selectOptions(within(echo).getByRole('combobox', { name: 'Wake word for Kitchen Echo' }), 'Jarvis');
    await waitFor(() => expect(rootRefreshes()).toBe(2));

    await user.click(within(echo).getByRole('button', { name: 'Install firmware update for Kitchen Echo' }));
    await waitFor(() => expect(rootRefreshes()).toBe(3));

    await user.click(within(echo).getByRole('button', { name: 'Drop In on Kitchen Echo' }));
    await waitFor(() => {
      expect(rootRefreshes()).toBe(4);
      expect(invalidate.mock.calls.filter(
        ([filters]) => JSON.stringify(filters?.queryKey) === JSON.stringify(['homehub-hardware', 'dev-echo']),
      )).toHaveLength(4);
    });
  });

  it('names missing Echo controls instead of inventing values', async () => {
    useHardware({ details: { ...details, 'dev-echo': [entity('update.kitchen_echo_firmware', 'off')] } });
    renderPanel();

    const echo = await screen.findByTestId('esphome-device-dev-echo');
    expect(within(echo).getByText('Status unknown')).toBeInTheDocument();
    expect(within(echo).getByText('Do Not Disturb control is not exposed by Home Hub for this node.')).toBeInTheDocument();
    expect(within(echo).getByText('No wake word select entity is published for this node.')).toBeInTheDocument();
    expect(within(echo).getByText(/Drop-In is unavailable for Kitchen Echo/)).toBeInTheDocument();
    expect(within(echo).getByText(/Echo Settings URL is not published/)).toBeInTheDocument();
  });

  it('explains the empty state and the adoption projects', async () => {
    useHardware({ devices: [] });
    renderPanel();

    expect(await screen.findByText('No ESPHome devices found')).toBeInTheDocument();
    expect(screen.getByText(/donut/)).toBeInTheDocument();
    expect(screen.getByText(/crown/)).toBeInTheDocument();
    expect(screen.getAllByText(/echo-dot-assist/).length).toBeGreaterThan(0);
    expect(screen.getByText(/adopted in Home Hub/i)).toBeInTheDocument();
    expect(screen.getByTestId('esphome-devices-count')).toHaveTextContent('0 devices');
  });

  it('shows the Update all Echos button when every updatable device is an Echo', async () => {
    const user = userEvent.setup();
    const officeEcho = hardware({
      id: 'dev-echo-2',
      name: 'Office Echo',
      model: 'hassmic Echo Show',
      area_id: 'office',
      area: 'Office',
    });
    useHardware({
      devices: [...HARDWARE, officeEcho],
      details: {
        ...details,
        'dev-voice': VOICE_ENTITIES.filter((entry) => entry.domain !== 'update'),
        'dev-echo-2': [entity('update.office_echo_firmware', 'on')],
      },
    });
    server.use(http.post('/api/homehub/echo_ota/update_all', () => HttpResponse.json({ queued: 2 })));
    renderPanel();

    const btn = await screen.findByRole('button', { name: /Update all Echos/i });
    expect(btn).toBeInTheDocument();
    await user.click(btn);
  });

  it('renders the Bluetooth speaker controls with their real states', async () => {
    const user = userEvent.setup();
    const calls = await captureHaServices();
    // A plain ESPHome voice satellite still gets the speaker controls: they are
    // driven by the entities, not by the Echo/hassmic label.
    const bluetooth = [
      ...VOICE_ENTITIES,
      entity('switch.bedroom_voice_bluetooth_pairing', 'off'),
      entity('button.bedroom_voice_bluetooth_disconnect', 'unknown'),
      entity('sensor.bedroom_voice_bluetooth_device', 'Pixel'),
    ];
    useHardware({ details: { ...details, 'dev-voice': bluetooth } });
    const first = renderPanel();

    const voice = await screen.findByTestId('esphome-device-dev-voice');
    expect(within(voice).getByLabelText('Bluetooth speaker for Bedroom Voice')).toBeInTheDocument();
    expect(within(voice).getByText('Connected: Pixel')).toBeInTheDocument();
    await user.click(within(voice).getByRole('button', { name: 'Pair Bluetooth on Bedroom Voice' }));
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'switch', service: 'turn_on', entity_id: 'switch.bedroom_voice_bluetooth_pairing',
    })));
    await user.click(within(voice).getByRole('button', { name: 'Disconnect Bluetooth on Bedroom Voice' }));
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'button', service: 'press', entity_id: 'button.bedroom_voice_bluetooth_disconnect',
    })));

    first.unmount();
    const paired = bluetooth.map((entry) => (entry.entity_id === 'switch.bedroom_voice_bluetooth_pairing'
      ? { ...entry, state: { state: 'on', attributes: {} } }
      : entry));
    useHardware({ details: { ...details, 'dev-voice': paired } });
    renderPanel();

    const pairedVoice = await screen.findByTestId('esphome-device-dev-voice');
    expect(within(pairedVoice).getByText('Paired')).toBeInTheDocument();
    expect(within(pairedVoice).queryByRole('button', { name: /Pair Bluetooth/ })).not.toBeInTheDocument();
  });

  it('shows a clear banner when the hardware registry cannot be read', async () => {
    server.use(http.get('/api/homehub/hardware', () => HttpResponse.json({
      status: 'FAILURE', message: 'Home Hub is offline',
    }, { status: 400 })));
    renderPanel();

    expect(await screen.findByRole('alert')).toHaveTextContent('Home Hub is unavailable');
  });
});
