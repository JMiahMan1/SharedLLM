import type { ReactElement } from 'react';
import { render } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import Weather from '../pages/Weather';

/** The weather page with a fresh query cache and a router, for its tests. */
export function renderWeatherPage(initialEntry = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const ui: ReactElement = (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Weather />
      </MemoryRouter>
    </QueryClientProvider>
  );
  return render(ui);
}
