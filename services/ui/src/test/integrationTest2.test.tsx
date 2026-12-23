import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import WeeklyDinners from '../components/recipes/WeeklyDinners';
import { readWeeklyTargets } from '../lib/weeklyTargets';

vi.mock('../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      cookbookWeekSuggestions: vi.fn(),
    },
  };
});

const m = vi.mocked((await import('../services/api')).api);

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });
}

function renderWeeklyDinners(props?: Partial<Parameters<typeof WeeklyDinners>[0]>) {
  const queryClient = makeQueryClient();
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <WeeklyDinners
          asUser={undefined}
          plan={{
            Mon: { title: null, cooked: false },
            Tue: { title: null, cooked: false },
            Wed: { title: null, cooked: false },
            Thu: { title: 'Existing', cooked: false },
            Fri: { title: null, cooked: false },
            Sat: { title: null, cooked: false },
            Sun: { title: null, cooked: false },
          }}
          onSave={vi.fn().mockResolvedValue(true)}
          onOpenRecipe={vi.fn()}
          onClose={vi.fn()}
          {...props}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...utils, queryClient };
}

describe('WeeklyDinners localStorage integration - exact test flow', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    m.cookbookWeekSuggestions.mockResolvedValue({ suggestions: [], all_planned: false });
  });

  it('should persist targets across remount - exact flow', async () => {
    const { unmount } = renderWeeklyDinners();
    
    // Click targets collapsed button to expand
    fireEvent.click(await screen.findByTestId('recipe-weekly-targets-collapsed'));
    
    // Type targets
    const calorieInput = screen.getByTestId('recipe-weekly-calorie-target');
    const proteinInput = screen.getByTestId('recipe-weekly-protein-target');
    fireEvent.change(calorieInput, { target: { value: '450' } });
    fireEvent.change(proteinInput, { target: { value: '30' } });
    
    // Wait for debounce
    await waitFor(() => expect(m.cookbookWeekSuggestions).toHaveBeenCalledTimes(1));
    
    // Close panel (unmount)
    unmount();
    
    // Reopen panel (remount)
    renderWeeklyDinners();
    
    // Wait for panel to be visible
    await screen.findByTestId('recipe-weekly-suggestions');
    
    // Targets should be visible with saved values (hasTarget is true)
    const calorieInput2 = screen.getByTestId('recipe-weekly-calorie-target');
    const proteinInput2 = screen.getByTestId('recipe-weekly-protein-target');
    expect(calorieInput2).toHaveValue('450');
    expect(proteinInput2).toHaveValue('30');
    expect(screen.getByTestId('recipe-weekly-clear-targets')).toBeInTheDocument();
    
    // Click Clear
    fireEvent.click(screen.getByTestId('recipe-weekly-clear-targets'));
    
    // Inputs should be empty
    expect(screen.getByTestId('recipe-weekly-calorie-target')).toHaveValue('');
    expect(screen.getByTestId('recipe-weekly-protein-target')).toHaveValue('');
  });
});
