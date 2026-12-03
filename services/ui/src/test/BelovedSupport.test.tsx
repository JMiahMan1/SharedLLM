import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { SupportSection } from '../components/chat/beloved/BelovedSections';
import { api } from '../services/api';

vi.mock('../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      getBelovedCycleSupport: vi.fn(),
    },
  };
});

const getBelovedCycleSupport = vi.mocked(api.getBelovedCycleSupport);

function renderSupport() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <SupportSection token="tok" spouseName="Alex" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('BelovedSupport', () => {
  beforeEach(() => vi.clearAllMocks());

  it('shows gentle support when wife has opted in', async () => {
    getBelovedCycleSupport.mockResolvedValue({
      available: true,
      phase: 'luteal',
      phase_label: 'Luteal',
      next_period_start: '2026-10-29',
      days_until_next_period: 7,
      confidence: 'medium',
      title: 'Before the next period',
      tips: ['Take the lower-effort option.'],
      encouragement: ['Patience and kindness help.'],
      meal_ideas: [{ label: 'Browse recipes', href: '/recipes' }],
      gentle_reminder: 'Her period is likely in 7 days.',
      disclaimer: 'Not medical advice.',
    });
    renderSupport();
    expect(await screen.findByTestId('beloved-support')).toBeInTheDocument();
    expect(screen.getByText('Her period is likely in 7 days.')).toBeInTheDocument();
    expect(screen.getByText('Browse recipes')).toBeInTheDocument();
    expect(screen.queryByText(/symptoms|flow|temperature|notes/i)).toBeInTheDocument(); // privacy note
  });

  it('shows unavailable when not opted in or not allowed', async () => {
    getBelovedCycleSupport.mockResolvedValue({ available: false, reason: 'not_opted_in' });
    renderSupport();
    expect(await screen.findByTestId('beloved-support-unavailable')).toBeInTheDocument();
  });
});
