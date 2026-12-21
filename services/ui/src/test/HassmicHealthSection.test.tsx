import { describe, expect, it } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { http, HttpResponse } from 'msw';
import HassmicHealthSection from '../components/devices/HassmicHealthSection';
import { restartCountsText, type HassmicHealth } from '../lib/hassmicHealth';
import { server } from './setup';

// A made-up Echo: no real household names, addresses or devices.
const DEVICE_ID = 'dev-echo';

function snapshot(over: Partial<HassmicHealth> = {}): HassmicHealth {
  return {
    supported: true,
    device_id: DEVICE_ID,
    entry_id: 'entry-echo',
    name: 'Test Echo',
    severity: 'ok',
    reasons: [],
    checked_at: new Date().toISOString(),
    reachable: true,
    firmware: { version: '2026.11.1', model: 'hassmic.echo-dot-assist' },
    online_updates: { available: false, installed_version: '2026.11.1', latest_version: '2026.11.1' },
    wake: {
      engine: 'microwakeword', engine_label: 'microWakeWord', online_updates: 'release',
      installed_models: ['hey_jarvis'], wanted_models: ['hey_jarvis'], missing_models: [],
      sensitivity: 'standard', sensitivity_label: 'Standard', sensitivity_reason: null, models_reason: null,
      last_detection: null,
    },
    arbitration: { in_network: true, logged_in: true },
    microphone: { state: 'off', reason: null, dead_since: null, last_automatic_reboot: null },
    network: { host: '192.168.10.21', port: 6053, has_web_login: true },
    restarts: { supported: true, connected: true, last: null, counts_24h: { restart: 0, drop: 0 }, reset_reason: null,
      uptime: 3600, missing_sensors: [] },
    errors: [],
    ...over,
  };
}

function renderSection() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}><HassmicHealthSection deviceId={DEVICE_ID} /></QueryClientProvider>,
  );
}

describe('HassmicHealthSection', () => {
  it('shows a healthy Echo as OK with what it runs and no errors', async () => {
    server.use(http.get(`/api/homehub/devices/${DEVICE_ID}/hassmic`, () => HttpResponse.json(snapshot())));
    renderSection();
    await screen.findByTestId('hassmic-health-status');
    const section = screen.getByTestId('section-hassmic-health');
    expect(within(section).getByTestId('hassmic-health-status')).toHaveTextContent('OK');
    expect(within(section).getByTestId('hassmic-health-reachable')).toHaveTextContent('Reachable');
    const facts = within(section).getByTestId('hassmic-health-facts');
    expect(facts).toHaveTextContent('microWakeWord');
    expect(facts).toHaveTextContent('hey_jarvis');
    expect(facts).toHaveTextContent('Standard');
    expect(within(section).getByTestId('hassmic-health-errors')).toHaveTextContent('None reported');
    expect(within(section).queryByTestId('hassmic-health-reasons')).toBeNull();
  });

  it('shows a degraded Echo with its reasons and its recent errors', async () => {
    server.use(http.get(`/api/homehub/devices/${DEVICE_ID}/hassmic`, () => HttpResponse.json(snapshot({
      severity: 'degraded',
      reasons: ['HomeHub does not hold its arbitration network key.',
        'Its wanted wake word models are not installed: okay_nabu.'],
      arbitration: { in_network: false, logged_in: true },
      wake: { ...snapshot().wake, missing_models: ['okay_nabu'] },
      errors: [{ source: 'hassmic', text: 'no arbitration beacon on UDP 2106' },
        { source: 'warning', text: 'its microphone stream went quiet' }],
    }))));
    renderSection();
    await screen.findByTestId('hassmic-health-status');
    const section = screen.getByTestId('section-hassmic-health');
    expect(within(section).getByTestId('hassmic-health-status')).toHaveTextContent('Needs attention');
    const reasons = within(section).getByTestId('hassmic-health-reasons');
    expect(reasons).toHaveTextContent('arbitration network key');
    expect(within(section).getByTestId('hassmic-health-facts')).toHaveTextContent('okay_nabu');
    const errors = within(section).getAllByTestId('hassmic-health-error');
    expect(errors).toHaveLength(2);
    expect(errors[0]).toHaveTextContent('no arbitration beacon');
    expect(errors[1]).toHaveTextContent('went quiet');
  });

  it('shows an offline Echo as not reachable', async () => {
    server.use(http.get(`/api/homehub/devices/${DEVICE_ID}/hassmic`, () => HttpResponse.json(snapshot({
      severity: 'offline', reachable: false,
      reasons: ['It is not connected to HomeHub, so nothing about it is known until it reconnects.'],
      wake: { engine: null, engine_label: null, installed_models: [], wanted_models: [] },
      arbitration: { in_network: false, logged_in: false },
      microphone: { state: null, reason: null },
    }))));
    renderSection();
    await screen.findByTestId('hassmic-health-status');
    const section = screen.getByTestId('section-hassmic-health');
    expect(within(section).getByTestId('hassmic-health-status')).toHaveTextContent('Offline');
    expect(within(section).getByTestId('hassmic-health-reachable')).toHaveTextContent('Not reachable');
    expect(within(section).getByTestId('hassmic-health-facts')).toHaveTextContent('Not known yet');
  });

  it('shows a microphone that delivers nothing, with its reason', async () => {
    server.use(http.get(`/api/homehub/devices/${DEVICE_ID}/hassmic`, () => HttpResponse.json(snapshot({
      severity: 'degraded',
      microphone: { state: 'on', reason: 'the microphone stream delivers nothing', dead_since: null },
    }))));
    renderSection();
    const facts = await screen.findByTestId('hassmic-health-facts');
    expect(facts).toHaveTextContent('Not delivering audio');
    expect(facts).toHaveTextContent('delivers nothing');
  });

  it('renders nothing for a device that is not an Echo', async () => {
    server.use(http.get(`/api/homehub/devices/${DEVICE_ID}/hassmic`,
      () => HttpResponse.json({ supported: false, device_id: DEVICE_ID })));
    const { container } = renderSection();
    await waitFor(() => expect(screen.queryByText('Reading its health...')).toBeNull());
    expect(container).toBeEmptyDOMElement();
  });

  it('says why the health could not be read', async () => {
    server.use(http.get(`/api/homehub/devices/${DEVICE_ID}/hassmic`,
      () => HttpResponse.json({ detail: 'The device hub did not answer' }, { status: 502 })));
    renderSection();
    expect(await screen.findByTestId('hassmic-health-failed')).toHaveTextContent('The device hub did not answer');
  });

  it('reads the health once and asks the Echo again only when refreshed', async () => {
    let reads = 0;
    let refreshes = 0;
    server.use(
      http.get(`/api/homehub/devices/${DEVICE_ID}/hassmic`, () => {
        reads += 1;
        return HttpResponse.json(snapshot());
      }),
      http.post(`/api/homehub/devices/${DEVICE_ID}/hassmic/refresh`, () => {
        refreshes += 1;
        return HttpResponse.json({ ...snapshot(), refreshing: true });
      }),
    );
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = render(
      <QueryClientProvider client={qc}><HassmicHealthSection deviceId={DEVICE_ID} /></QueryClientProvider>,
    );
    await screen.findByTestId('hassmic-health-status');
    expect(reads).toBe(1);

    // The page re-rendering (a device update) does not poll: no new read within the stale window.
    view.rerender(
      <QueryClientProvider client={qc}><HassmicHealthSection deviceId={DEVICE_ID} /></QueryClientProvider>,
    );
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(reads).toBe(1);

    await userEvent.click(screen.getByTestId('hassmic-health-refresh'));
    await waitFor(() => expect(refreshes).toBe(1));
  });
});

describe('restartCountsText', () => {
  it('says what happened in the last day', () => {
    expect(restartCountsText({ restart: 2, drop: 1, unknown: 0 })).toBe('2 restarts, 1 drop in 24 h');
    expect(restartCountsText({ restart: 0, drop: 0 })).toBeNull();
    expect(restartCountsText(null)).toBeNull();
  });
});
