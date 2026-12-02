import { beforeEach, describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import Devices from '../pages/Devices';
import { EchoDropInClient } from '../lib/echoDropInClient';
import { renderWithProviders } from './render';
import { server } from './setup';

// Whole-page Devices imports SharedFilesPanel -> PdfViewer, whose pdfjs worker
// URL is irrelevant to the ESPHome panel. Keep it out of this suite's module graph.
vi.mock('../components/workspace/viewers/PdfViewer', () => ({ PdfViewer: () => null }));

interface HaServiceCall {
  domain: string;
  service: string;
  entity_id: string;
  service_data?: Record<string, unknown> | null;
}

const hardware = (over: Record<string, unknown>) => ({
  id: 'dev-kitchen',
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
  entry_id: 'e-kitchen',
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

const DEVICES = [
  hardware({}),
  hardware({ id: 'dev-bedroom', name: 'Bedroom Voice', model: 'ESP32-S3-BOX-3', area_id: 'bedroom', area: 'Bedroom' }),
  hardware({ id: 'dev-lamp', name: 'Reading lamp', model: 'Bulb', domain: 'wiz', label: 'WiZ', area: 'Living room' }),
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

const ENTITIES: Record<string, unknown[]> = {
  'dev-kitchen': [
    entity('assist_satellite.kitchen_echo', 'idle'),
    entity('sensor.kitchen_echo_drop_in', 'idle'),
    entity('button.kitchen_echo_end_drop_in', 'off'),
    entity('input_boolean.kitchen_echo_dnd', 'off'),
  ],
  'dev-bedroom': [
    entity('assist_satellite.bedroom_voice', 'idle'),
    entity('select.bedroom_voice_wake_word', 'Alexa', { options: ['Alexa', 'Jarvis'] }),
  ],
  'dev-lamp': [entity('light.reading_lamp', 'on')],
};

const detail = (id: string) => {
  const base = DEVICES.find((device) => device.id === id) ?? DEVICES[0];
  return { ...base, entity_list: ENTITIES[id] ?? [], children: [], entry: null };
};

beforeEach(() => {
  window.location.hash = '#devices';
  server.use(
    http.get('/api/homehub/hardware', () => HttpResponse.json({ devices: DEVICES, areas: [] })),
    http.get('/api/homehub/hardware/:id', ({ params }) => HttpResponse.json(detail(String(params.id)))),
  );
});

describe('Devices > ESPHome devices', () => {
  it('lists every ESPHome device the hub manages on the admin devices tab', async () => {
    renderWithProviders(<Devices />);

    const tabs = await screen.findByTestId('devices-sections');
    expect(within(tabs).getByRole('tab', { name: 'Your devices' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByTestId('esphome-device-dev-kitchen')).toBeInTheDocument();
    expect(screen.getByTestId('esphome-device-dev-bedroom')).toBeInTheDocument();
    expect(screen.queryByTestId('esphome-device-dev-lamp')).not.toBeInTheDocument();
    expect(screen.getByTestId('esphome-devices-count')).toHaveTextContent('2 devices');
    expect(screen.getByLabelText('ESPHome devices')).toBeInTheDocument();

    const panel = screen.getByRole('tabpanel');
    expect(panel).toContainElement(document.getElementById('devices-hardware'));
    expect(panel).toContainElement(document.getElementById('devices-esphome'));
    expect(panel).toContainElement(document.getElementById('devices-light-groups'));
  });

  it('opens the devices tab when the #devices-esphome link is followed', async () => {
    window.location.hash = '#devices-esphome';
    renderWithProviders(<Devices />, { route: '/devices#devices-esphome' });

    const tabs = await screen.findByTestId('devices-sections');
    expect(within(tabs).getByRole('tab', { name: 'Your devices' })).toHaveAttribute('aria-selected', 'true');
    expect(await screen.findByTestId('esphome-device-dev-kitchen')).toBeInTheDocument();
  });

  it('keeps the DND switch and Drop-In button working inside Devices', async () => {
    const user = userEvent.setup();
    const calls: HaServiceCall[] = [];
    server.use(http.post('/execute/ha_service', async ({ request }) => {
      calls.push((await request.json()) as HaServiceCall);
      return HttpResponse.json({ status: 'SUCCESS' });
    }));
    // Drop-In starts the WebSocket client, not an esphome service call.
    const connectSpy = vi.spyOn(EchoDropInClient.prototype, 'connect').mockResolvedValue(undefined);
    localStorage.setItem('jarvis_api_key', 'test-token');
    renderWithProviders(<Devices />);

    const dnd = await screen.findByRole('switch', { name: 'Do Not Disturb for Kitchen Echo' });
    expect(dnd).toHaveAttribute('aria-checked', 'false');
    await user.click(dnd);
    expect(dnd).toHaveAttribute('aria-checked', 'true');
    await waitFor(() => expect(calls).toContainEqual(expect.objectContaining({
      domain: 'input_boolean', service: 'turn_on', entity_id: 'input_boolean.kitchen_echo_dnd',
    })));

    await user.click(screen.getByRole('button', { name: 'Drop In on Kitchen Echo' }));
    await waitFor(() => expect(connectSpy).toHaveBeenCalledTimes(1));
    expect(calls).not.toContainEqual(expect.objectContaining({
      domain: 'esphome', service: 'kitchen_echo_drop_in',
    }));
  });

  it('falls back to the Family tab without ESPHome devices when Home Hub is disabled', async () => {
    window.location.hash = '#devices-esphome';
    server.use(http.get('/api/integrations/status', () => HttpResponse.json({
      homehub: { enabled: false }, home_assistant: { enabled: true },
    })));
    renderWithProviders(<Devices />, { route: '/devices#devices-esphome' });

    expect(await screen.findByText('Family devices')).toBeInTheDocument();
    expect(screen.queryByTestId('esphome-devices-count')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('ESPHome devices')).not.toBeInTheDocument();
    expect(document.getElementById('devices-tab-devices')).toBeNull();
    // With only the family tab left, the tablist itself is not rendered.
    expect(screen.queryByTestId('devices-sections')).not.toBeInTheDocument();
  });
});
