import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import type { ReactNode } from 'react';
import * as dashboards from '../lib/dashboards';
import Rooms from './Rooms';

vi.mock('../lib/dashboards', async (importOriginal) => {
  const real = (await importOriginal()) as Record<string, unknown>;
  return {
    ...real,
    getRooms: vi.fn(),
  };
});
vi.mock('../services/api', () => ({ api: { callHaService: vi.fn().mockResolvedValue({ status: 'SUCCESS' }) }, apiClient: {} }));
vi.mock('../lib/mediaToken', () => ({ useMediaToken: () => null }));
let mockUser = { username: 'parent', is_admin: true };
vi.mock('../context/AuthContext', () => ({ useAuth: () => ({ user: mockUser }) }));
vi.mock('react-hot-toast', () => {
  const toast = Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() });
  return { default: toast };
});

function wrap(ui: ReactNode, isAdmin: boolean) {
  mockUser = { username: 'parent', is_admin: isAdmin };
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/rooms']}>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Rooms', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(dashboards.getRooms).mockResolvedValue({ floors: [], areas: [], unassigned: [] });
  });

  it('shows admins a Map rooms (BLE) link to /room-detection', async () => {
    wrap(<Rooms />, true);
    const link = await screen.findByRole('link', { name: 'Map rooms (BLE)' });
    expect(link).toHaveAttribute('href', '/room-detection');
  });

  it('hides the Map rooms (BLE) link from members who are not admins', async () => {
    wrap(<Rooms />, false);
    expect(screen.queryByRole('link', { name: 'Map rooms (BLE)' })).toBeNull();
  });

  it('keeps the existing room actions for admins', async () => {
    wrap(<Rooms />, true);
    expect(screen.getByRole('button', { name: 'Add room' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Climate' })).toHaveAttribute('href', '/climate');
    expect(screen.getByRole('link', { name: 'Energy' })).toHaveAttribute('href', '/energy');
    expect(screen.getByRole('link', { name: 'People' })).toHaveAttribute('href', '/wander');
  });
});
