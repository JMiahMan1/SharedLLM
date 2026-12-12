import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import userEvent from '@testing-library/user-event';
import PlaceSearch from './PlaceSearch';
import { api } from '../../services/api';

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return { ...actual, api: { ...(actual.api as Record<string, unknown>), searchPlaces: vi.fn() } };
});

const searchPlaces = vi.mocked(api.searchPlaces);
const cafe = { name: 'Starbucks', address: '680 South Mill Avenue, Tempe, AZ', lat: 33.4255, lon: -111.94, kind: 'place', bbox: null };
const home = { id: 'zone.home', name: 'Home', lat: 33.4, lon: -111.9 };

const renderSearch = (props: Partial<Parameters<typeof PlaceSearch>[0]> = {}) => {
  const onPick = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PlaceSearch onPick={onPick} {...props} />
    </QueryClientProvider>,
  );
  return { onPick, input: screen.getByRole('combobox', { name: 'Search places' }) };
};

describe('PlaceSearch', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    searchPlaces.mockResolvedValue({ results: [cafe], available: true });
  });

  it('matches the family places as you type, before asking the server', async () => {
    const { onPick, input } = renderSearch({ localPlaces: [home] });
    await userEvent.type(input, 'ho');
    const option = await screen.findByRole('option', { name: /Home/ });
    expect(searchPlaces).not.toHaveBeenCalled();
    await userEvent.click(option);
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ name: 'Home', local: true, lat: 33.4 }));
  });

  it('asks the server near the map once typing pauses, and picks with the keyboard', async () => {
    const getNear = vi.fn(() => ({ lat: 33.42, lon: -111.93 }));
    const { onPick, input } = renderSearch({ getNear });
    await userEvent.type(input, 'Starbucks');
    await screen.findByRole('option', { name: /Starbucks/ });
    expect(searchPlaces).toHaveBeenCalledTimes(1);
    expect(searchPlaces).toHaveBeenCalledWith('Starbucks', { lat: 33.42, lon: -111.93 }, expect.anything());
    await userEvent.keyboard('{ArrowDown}{Enter}');
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ name: 'Starbucks', address: cafe.address }));
    expect(input).toHaveValue('Starbucks');
  });

  it('says when nothing matched, with a hint about whole words', async () => {
    searchPlaces.mockResolvedValue({ results: [], available: true });
    const { input } = renderSearch();
    await userEvent.type(input, 'Phoen{Enter}');
    expect(await screen.findByTestId('place-search-status')).toHaveTextContent(/Try a whole word/);
  });

  it('says when search is down instead of claiming there is nothing', async () => {
    searchPlaces.mockResolvedValue({ results: [], available: false });
    const { input } = renderSearch();
    await userEvent.type(input, 'Phoenix{Enter}');
    expect(await screen.findByTestId('place-search-status')).toHaveTextContent('Search is unavailable right now.');
  });

  it('never sends one or two letters', async () => {
    const { input } = renderSearch();
    await userEvent.type(input, 'ab{Enter}');
    await waitFor(() => expect(searchPlaces).not.toHaveBeenCalled());
  });
});
