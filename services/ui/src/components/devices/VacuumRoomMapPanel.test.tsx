import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import * as roomMap from '../../lib/roomMap';
import VacuumRoomMapPanel from './VacuumRoomMapPanel';

vi.mock('../../lib/roomMap', async (importOriginal) => {
  const real = (await importOriginal()) as Record<string, unknown>;
  return {
    ...real,
    getVacuumRooms: vi.fn(),
    updateVacuumRooms: vi.fn(),
    testVacuumSegment: vi.fn(),
  };
});

const mockGetVacuumRooms = vi.mocked(roomMap.getVacuumRooms);
const mockUpdateVacuumRooms = vi.mocked(roomMap.updateVacuumRooms);
const mockTestVacuumSegment = vi.mocked(roomMap.testVacuumSegment);

const vacuums: roomMap.VacuumRoomEntry[] = [
  {
    entity_id: 'vacuum.downstairs',
    name: 'Roborock S5 Max',
    state: 'docked',
    floor: null,
    current_room_id: null,
    current_room: null,
    current_area_id: null,
    current_area_name: null,
    segments: [
      { id: 1, name: 'Room 1', mapped_area_id: null, mapped_area_name: null, source: 'unmapped' },
      { id: 2, name: 'Room 2', mapped_area_id: null, mapped_area_name: null, source: 'unmapped' },
      { id: 3, name: 'Room 3', mapped_area_id: null, mapped_area_name: null, source: 'unmapped' },
      { id: 4, name: 'Room 4', mapped_area_id: null, mapped_area_name: null, source: 'unmapped' },
      { id: 5, name: 'Room 5', mapped_area_id: null, mapped_area_name: null, source: 'unmapped' },
    ],
    area_map: {},
    ble_tracker: null,
    ble_auto_learn: false,
    ble_votes: {},
  },
];

const areas: Array<{ area_id: string; name: string }> = [
  { area_id: 'kitchen', name: 'Kitchen' },
  { area_id: 'living_room', name: 'Living Room' },
];

function wrap(ui: ReactNode) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      {ui}
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockGetVacuumRooms.mockResolvedValue({ vacuums, areas });
  mockUpdateVacuumRooms.mockResolvedValue(vacuums[0]);
  mockTestVacuumSegment.mockResolvedValue({ ok: true });
});

describe('VacuumRoomMapPanel', () => {
  it('renders a vacuum with Room 1..Room 5 and HomeHub area dropdowns', async () => {
    wrap(<VacuumRoomMapPanel />);
    await screen.findByText('Roborock S5 Max');
    expect(await screen.findByText('Room 1 (ID 1)')).toBeInTheDocument();
    expect(await screen.findByText('Room 5 (ID 5)')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Area for Room 1' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Area for Room 5' })).toBeInTheDocument();
    expect(screen.getAllByTestId('vacuum-test-segment')).toHaveLength(5);
  });

  it('changing a segment area dropdown calls PUT with the updated area_map', async () => {
    wrap(<VacuumRoomMapPanel />);
    await screen.findByText('Roborock S5 Max');
    const select = screen.getByRole('combobox', { name: 'Area for Room 1' });
    fireEvent.change(select, { target: { value: 'kitchen' } });
    await vi.waitFor(() => {
      expect(mockUpdateVacuumRooms).toHaveBeenCalledWith('vacuum.downstairs', expect.objectContaining({ area_map: expect.anything() }));
    });
    const call = mockUpdateVacuumRooms.mock.calls[mockUpdateVacuumRooms.mock.calls.length - 1];
    expect(call[0]).toBe('vacuum.downstairs');
    expect(call[1].area_map).toEqual({ 'Room 1': 'kitchen' as unknown as number });
  });

  it('clicking Test calls POST test_segment with segment_id', async () => {
    wrap(<VacuumRoomMapPanel />);
    await screen.findByText('Roborock S5 Max');
    const buttons = screen.getAllByTestId('vacuum-test-segment');
    fireEvent.click(buttons[0]);
    await vi.waitFor(() => {
      expect(mockTestVacuumSegment).toHaveBeenCalledWith('vacuum.downstairs', 1);
    });
  });

  it('toggling BLE auto-calibration calls PUT with ble_auto_learn', async () => {
    wrap(<VacuumRoomMapPanel />);
    await screen.findByText('Roborock S5 Max');
    fireEvent.click(screen.getByTestId('vacuum-ble-auto-learn'));
    await vi.waitFor(() => {
      expect(mockUpdateVacuumRooms).toHaveBeenCalledWith('vacuum.downstairs', { ble_auto_learn: true });
    });
  });
});
