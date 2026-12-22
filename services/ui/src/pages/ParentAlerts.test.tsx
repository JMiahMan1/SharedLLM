import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import ParentAlerts from './ParentAlerts';
import { api } from '../services/api';

vi.mock('../context/AuthContext', () => ({
  useAuth: () => ({
    user: { username: 'alex', display_name: 'Alex', family_role: 'father', is_admin: true },
  }),
}));

vi.mock('../services/api', () => ({
  api: {
    getParentAlerts: vi.fn(),
    pushAction: vi.fn(),
  },
}));

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <ParentAlerts />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('ParentAlerts page', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders SOS and screen-time alerts and triggers callback actions', async () => {
    vi.mocked(api.getParentAlerts).mockResolvedValue({
      status: 'SUCCESS',
      alerts: [
        {
          id: 'a1',
          kind: 'sos',
          category: 'family_safety',
          title: 'SOS from Leo',
          body: 'Leo needs help.',
          created_at: '2026-12-22T10:00:00Z',
          read: false,
          data: { person: 'leo', sos: true },
          actions: [],
        },
        {
          id: 'a2',
          kind: 'screen_time_request',
          category: 'family_safety',
          title: 'More screen time?',
          body: 'Leo asks for 30 more minutes.',
          created_at: '2026-12-22T09:30:00Z',
          read: true,
          data: { username: 'leo', minutes: 30 },
          actions: [
            {
              label: 'Approve 30 min',
              type: 'callback',
              callback: 'more_time_decide',
              params: { id: 5, grant: true },
            },
          ],
        },
      ],
    });
    vi.mocked(api.pushAction).mockResolvedValue({ status: 'SUCCESS', message: 'Approved' });

    renderPage();

    await waitFor(() => expect(screen.getByTestId('parent-alerts-page')).toBeInTheDocument());
    expect(screen.getAllByTestId('parent-alert-item')).toHaveLength(2);
    expect(screen.getByText('SOS from Leo')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Approve 30 min' }));
    await waitFor(() =>
      expect(vi.mocked(api.pushAction)).toHaveBeenCalledWith('more_time_decide', { id: 5, grant: true }),
    );
  });

  it('shows empty state when there are no parent alerts', async () => {
    vi.mocked(api.getParentAlerts).mockResolvedValue({ status: 'SUCCESS', alerts: [] });
    renderPage();
    await waitFor(() => expect(screen.getByText('No alerts')).toBeInTheDocument());
  });
});
