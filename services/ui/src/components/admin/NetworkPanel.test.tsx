import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import NetworkPanel from './NetworkPanel';
import { api } from '../../services/api';
import type { NetworkStatus } from '../../lib/network';

vi.mock('../../services/api', () => ({
  api: {
    getNetworkStatus: vi.fn(),
    checkNetwork: vi.fn(),
    saveRouterSettings: vi.fn(),
    getRouterLog: vi.fn(async () => ({ lines: [{ id: 1, time: 1_792_000_000, level: 'err', msg: 'kernel: oops' }] })),
    getNetworkUsage: vi.fn(async (hours: number) => ({
      hours,
      source: 'nlbw',
      devices: [{ mac: 'aa', name: 'server', ip: '192.0.2.205', network: 'devices', down: 5 * 1024 ** 3, up: 1024 ** 2, bytes: 5 * 1024 ** 3 + 1024 ** 2 }],
      networks: [{ name: 'devices', down: 5 * 1024 ** 3, up: 1024 ** 2 }],
      series: [{ t: '2026-10-16T09', down: 100, up: 10 }, { t: '2026-10-16T10', down: 5 * 1024 ** 3, up: 1024 ** 2 }],
      bucket: 'hour',
    })),
    getInternetOutages: vi.fn(async () => ({ days: 30, outages: [{ start: 1_792_000_000, end: 1_792_001_080, minutes: 18 }] })),
    getNetworkDevices: vi.fn(async () => ({ devices: [] })),
    updateNetworkDevice: vi.fn(async () => ({ status: 'ok' })),
    forgetNetworkDevice: vi.fn(async () => ({ status: 'ok' })),
    getUsers: vi.fn(async () => []),
    previewOpenWrtChanges: vi.fn(),
  },
}));

const HOGGED: NetworkStatus = {
  configured: true,
  connected: true,
  internet: true,
  checked_at: Date.now() / 1000,
  router: { model: 'Test router', version: '25.12', uptime: 3 * 86400, memory_free_pct: 58 },
  radios: [{
    device: 'wl0-ap0', ssid: 'Home-Devices', band: '2.4 GHz', channel: 4, busy_pct: 82,
    clients: [
      { mac: 'aa', name: 'server', ip: '192.0.2.205', signal: -45, rx_mbps: 72.2, tx_mbps: 19.5, airtime_pct: 55, connected_s: 100 },
      { mac: 'bb', name: 'LivingRoomTv', ip: '192.0.2.160', signal: -78, rx_mbps: 65, tx_mbps: 65, airtime_pct: 0.4, connected_s: 100 },
    ],
  }],
  conntrack: { count: 1200, max: 15360 },
  events: [{ time: Date.now() / 1000, title: 'server is crowding the 2.4 GHz Wi-Fi', body: 'Other devices may lose their connection.', tag: 'admin:network:airtime:wl0' }],
};

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><MemoryRouter><NetworkPanel /></MemoryRouter></QueryClientProvider>);
}

describe('NetworkPanel', () => {
  beforeEach(() => vi.clearAllMocks());

  it('previews a proposed OpenWrt config and shows the diff', async () => {
    vi.mocked(api.getNetworkStatus).mockResolvedValue(HOGGED);
    vi.mocked(api.previewOpenWrtChanges).mockResolvedValue({
      router: 'router', ok: true, diff: '--- network\n+++ network\n@@ -1 +1 @@\n-option old \n+option new',
      violations: [],
    });
    renderPanel();
    const proposed = await screen.findByLabelText('Proposed config');
    fireEvent.change(proposed, { target: { value: 'option old \n' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview changes' }));
    await waitFor(() => expect(api.previewOpenWrtChanges).toHaveBeenCalledWith({
      router: 'router', current: {}, proposed: { network: 'option old \n' },
    }));
    expect(await screen.findByTestId('openwrt-result')).toHaveTextContent('Safe to apply');
    expect(screen.getByTestId('openwrt-result')).toHaveTextContent('option new');
  });

  it('shows the guard violations for an unsafe config', async () => {
    vi.mocked(api.getNetworkStatus).mockResolvedValue(HOGGED);
    vi.mocked(api.previewOpenWrtChanges).mockRejectedValue(Object.assign(new Error('unsafe'), {
      response: { data: { detail: { message: 'unsafe OpenWrt config change refused', router: 'router', ok: false,
        diff: '--- network\n+++ network\n', violations: [{ rule: 'lockout', message: 'Drops the only management interface', path: 'network' }] } } },
    }));
    renderPanel();
    const proposed = await screen.findByLabelText('Proposed config');
    fireEvent.change(proposed, { target: { value: 'option disabled \n' } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview changes' }));
    const result = await screen.findByTestId('openwrt-result');
    expect(result).toHaveTextContent('unsafe OpenWrt config change refused');
    expect(result).toHaveTextContent('Drops the only management interface (network)');
  });

  it('offers setup before a router is connected', async () => {
    vi.mocked(api.getNetworkStatus).mockResolvedValue({ configured: false, internet: true });
    renderPanel();
    expect(await screen.findByText('Not set up')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Set up' })).toBeTruthy();
    expect(screen.queryByText('Router log')).toBeNull();
  });

  it('shows a crowded channel and the device crowding it', async () => {
    vi.mocked(api.getNetworkStatus).mockResolvedValue(HOGGED);
    renderPanel();
    expect(await screen.findByText('Connected')).toBeTruthy();
    expect(screen.getByText('Congested | 82% busy')).toBeTruthy();
    expect(screen.getByText('55% airtime')).toBeTruthy();
    // Under 1% is not worth showing.
    expect(screen.queryByText('0% airtime')).toBeNull();
    expect(screen.getByText(/Weak \(-78 dBm\)/)).toBeTruthy();
    expect(screen.getByText('server is crowding the 2.4 GHz Wi-Fi')).toBeTruthy();
    expect(await screen.findByTestId('traffic-chart')).toBeTruthy();
    expect(screen.getByText(/every device, wired and Wi-Fi/)).toBeTruthy();
    expect(screen.getAllByText(/5\.00 GB/).length).toBeGreaterThan(0);
    expect(await screen.findByText('18 min')).toBeTruthy();
    expect(await screen.findByText(/kernel: oops/)).toBeTruthy();
  });

  it('keeps the stored password when the field is left blank', async () => {
    vi.mocked(api.getNetworkStatus).mockResolvedValue(HOGGED);
    vi.mocked(api.saveRouterSettings).mockResolvedValue(HOGGED);
    renderPanel();
    fireEvent.click(await screen.findByRole('button', { name: 'Router login' }));
    expect(screen.getByLabelText('Router password').getAttribute('placeholder')).toBe('Unchanged');
    // No router address is assumed: the field starts empty.
    expect((screen.getByLabelText('Router address') as HTMLInputElement).value).toBe('');
    fireEvent.change(screen.getByLabelText('Router address'), { target: { value: 'https://192.0.2.1' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save and check' }));
    await waitFor(() => expect(api.saveRouterSettings).toHaveBeenCalledWith({
      url: 'https://192.0.2.1', username: 'jarvis', password: undefined,
    }));
  });

  it('says when only Wi-Fi devices are counted', async () => {
    vi.mocked(api.getNetworkStatus).mockResolvedValue(HOGGED);
    vi.mocked(api.getNetworkUsage).mockResolvedValueOnce({
      hours: 24, source: 'wifi', devices: [], networks: [], series: [], bucket: 'hour',
    });
    renderPanel();
    expect(await screen.findByText(/Wi-Fi devices only/)).toBeTruthy();
    expect(screen.getByText(/Collecting/)).toBeTruthy();
  });
});
