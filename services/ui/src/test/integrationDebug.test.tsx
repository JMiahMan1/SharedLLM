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

describe('Integration debug', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    m.cookbookWeekSuggestions.mockResolvedValue({ suggestions: [], all_planned: false });
  });

  it('should show localStorage at each step', async () => {
    const { unmount } = renderWeeklyDinners();
    
    console.log('After first render, localStorage:', localStorage.getItem('jarvis-weekly-dinner-targets'));
    console.log('readWeeklyTargets:', readWeeklyTargets('me'));
    
    // Click targets collapsed button to expand
    fireEvent.click(await screen.findByTestId('recipe-weekly-targets-collapsed'));
    
    console.log('After click collapsed, localStorage:', localStorage.getItem('jarvis-weekly-dinner-targets'));
    
    // Type targets
    const calorieInput = screen.getByTestId('recipe-weekly-calorie-target');
    const proteinInput = screen.getByTestId('recipe-weekly-protein-target');
    fireEvent.change(calorieInput, { target: { value: '450' } });
    fireEvent.change(proteinInput, { target: { value: '30' } });
    
    console.log('After typing, localStorage:', localStorage.getItem('jarvis-weekly-dinner-targets'));
    console.log('readWeeklyTargets after typing:', readWeeklyTargets('me'));
    
    // Wait for debounce
    await waitFor(() => expect(m.cookbookWeekSuggestions).toHaveBeenCalledTimes(1));
    
    console.log('After waitFor, localStorage:', localStorage.getItem('jarvis-weekly-dinner-targets'));
    
    // Close panel (unmount)
    unmount();
    
    console.log('After unmount, localStorage:', localStorage.getItem('jarvis-weekly-dinner-targets'));
    
    // Reopen panel (remount)
    renderWeeklyDinners();
    
    console.log('After remount, localStorage:', localStorage.getItem('jarvis-weekly-dinner-targets'));
    console.log('readWeeklyTargets on remount:', readWeeklyTargets('me'));
    
    // Wait for panel to be visible
    await screen.findByTestId('recipe-weekly-suggestions');
    
    console.log('After findByTestId, localStorage:', localStorage.getItem('jarvis-weekly-dinner-targets'));
    
    // Check what's rendered
    const calorieInput2 = screen.getByTestId('recipe-weekly-calorie-target');
    expect(calorieInput2).toHaveValue('450');
  });
});