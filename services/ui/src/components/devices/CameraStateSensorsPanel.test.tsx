import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import CameraStateSensorsPanel from './CameraStateSensorsPanel';
import * as css from '../../lib/cameraStateSensors';
import {
  clampRegion, detectionText, draftOf, draftProblem, regionFromPoints, type StateSensorSettings,
} from '../../lib/cameraStateSensors';

vi.mock('../../lib/cameraStateSensors', async (importOriginal) => ({
  ...((await importOriginal()) as Record<string, unknown>),
  getStateSensorSettings: vi.fn(),
  addStateSensor: vi.fn(),
  changeStateSensor: vi.fn(),
  captureStateReference: vi.fn(),
  detectStateSensor: vi.fn(),
  deleteStateReference: vi.fn(),
  deleteStateSensor: vi.fn(),
}));

const DEFAULTS = {
  region: { x: 0.2, y: 0.2, width: 0.6, height: 0.6 },
  poll_interval: 30, debounce_checks: 2, device_class: 'door' as const, twin_sensor_entity_id: null,
};

const EMPTY: StateSensorSettings = {
  configured: false, enabled: false, state: null, reason: null,
  cameras: [{ entity_id: 'camera.garage', name: 'Garage camera' }], twins: [],
  defaults: DEFAULTS,
  limits: { poll_interval: [5, 3600], debounce_checks: [1, 10], device_classes: ['door', 'garage_door', 'opening', 'window'] },
  sensors: [],
};

const SENSOR = {
  id: 's1', name: 'Garage door', entity_id: 'binary_sensor.garage_door_visual',
  camera_entity_id: 'camera.garage', camera_name: 'Garage camera',
  region: { x: 0.2, y: 0.2, width: 0.6, height: 0.6 }, twin_sensor_entity_id: null,
  poll_interval: 30, debounce_checks: 2, device_class: 'garage_door' as const, enabled: true,
  references: [{ id: 'r1', label: 'open' as const, created: '', description: '', thumbnail: null }],
  current: null,
};

function renderPanel() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}><CameraStateSensorsPanel /></QueryClientProvider>);
}

describe('camera state sensor helpers', () => {
  it('keeps a region inside the picture', () => {
    expect(clampRegion({ x: 0.8, y: 0.9, width: 0.5, height: 0.5 })).toEqual({ x: 0.5, y: 0.5, width: 0.5, height: 0.5 });
    expect(clampRegion({ x: -0.2, y: 0.4, width: 0.01, height: 2 })).toEqual({ x: 0, y: 0, width: 0.02, height: 1 });
    expect(regionFromPoints(0.6, 0.7, 0.2, 0.3)).toEqual({ x: 0.2, y: 0.3, width: 0.4, height: 0.4 });
  });

  it('needs a name, a camera and a usable region', () => {
    expect(draftProblem(draftOf(null, DEFAULTS))).toMatch(/name/);
    const withCamera = { ...draftOf(null, DEFAULTS), camera_entity_id: 'camera.garage', name: 'Gate' };
    expect(draftProblem(withCamera)).toBeNull();
    expect(draftProblem({ ...withCamera, region: { x: 0, y: 0, width: 0.01, height: 0.5 } })).toMatch(/larger/);
    expect(draftProblem({ ...withCamera, poll_interval: 1 })).toMatch(/5 to 3600/);
    expect(draftProblem({ ...withCamera, debounce_checks: 0 })).toMatch(/1 to 10/);
  });

  it('says what it sees, with a reason when unknown', () => {
    expect(detectionText({ state: 'open', confidence: 0.92, reason: null })).toBe('Open (92%)');
    expect(detectionText({ state: 'closed', confidence: 0.5, reason: null })).toBe('Closed (50%)');
    expect(detectionText({ state: 'unknown', confidence: 0, reason: 'too dark' })).toBe('Unknown: too dark');
  });
});

describe('camera state sensor panel', () => {
  beforeEach(() => {
    vi.mocked(css.getStateSensorSettings).mockResolvedValue(EMPTY);
    vi.mocked(css.addStateSensor).mockResolvedValue({
      ...EMPTY, configured: true, created_id: 's1', sensors: [SENSOR],
    });
    vi.mocked(css.captureStateReference).mockResolvedValue({ ...EMPTY, configured: true, sensors: [SENSOR] });
    vi.mocked(css.detectStateSensor).mockResolvedValue({
      sensor_id: 's1', state: 'open', confidence: 0.92, matched_reference: 'open', reason: null,
      brightness: 120, scores: { open: 0.92, closed: 0.1 }, published_state: 'on',
    });
  });

  it('adds a sensor, captures a reference and shows the live preview', async () => {
    renderPanel();
    await screen.findByText(/No camera state sensors yet/);
    fireEvent.click(screen.getByRole('button', { name: /Add camera state sensor/ }));
    expect(screen.getByTestId('camera-state-region')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Garage door' } });
    fireEvent.click(screen.getByRole('button', { name: 'Capture as Open' }));
    await waitFor(() => expect(css.addStateSensor).toHaveBeenCalled());
    await waitFor(() => expect(css.captureStateReference).toHaveBeenCalledWith('s1', 'open', expect.any(String)));
    expect(await screen.findByTestId('camera-state-preview')).toHaveTextContent('Current: Open (92%)');
  });
});
