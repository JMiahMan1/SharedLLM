import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import ArcadeScores from './ArcadeScores';
import { api } from '../../services/api';
import type { ArcadeFamilyScoresResponse } from '../../types/api';

const played = (games: number, wins: number, best: number | null = null) => ({ games, wins, best });
const scores: ArcadeFamilyScoresResponse = {
  success: true, arcade_available: true, is_admin: false,
  results: [
    { game: 'checkers', ended_at: 1767000000, players: [
      { name: 'Alex', score: null, won: true, computer: false, place: 1, person: 1 },
      { name: 'Computer', score: null, won: false, computer: true, place: 2, person: null },
    ] },
    { game: 'jubilee', ended_at: 1766913600, players: [
      { name: 'Robin', score: 1240, won: true, computer: false, place: 1, person: 2 },
      { name: 'Alex', score: 350, won: false, computer: false, place: 2, person: 1 },
    ] },
  ],
  people: [
    { id: 1, name: 'Alex', kind: 'family', last_played: 1767000000, games: 3, wins: 2, by_game: { checkers: played(1, 1), jubilee: played(2, 1, 350) } },
    { id: 2, name: 'Robin', kind: 'guest', last_played: 1766913600, games: 1, wins: 1, by_game: { jubilee: played(1, 1, 1240) } },
  ],
};

function show(data: Partial<ArcadeFamilyScoresResponse> = {}) {
  const ask = vi.spyOn(api, 'getArcadeFamilyScores').mockResolvedValue({ ...scores, ...data });
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ArcadeScores /></QueryClientProvider>);
  return ask;
}

describe('ArcadeScores', () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it('ranks people by wins and names the winner of every match, also without points', async () => {
    show();
    const lines = await screen.findAllByTestId('arcade-scores-person');
    expect(lines.map((line) => within(line).getByText(/wins?$/).textContent)).toEqual(['2 wins', '1 win']);
    expect(within(lines[1]).getByText('Guest')).toBeInTheDocument();
    expect(screen.getByText('Alex won')).toBeInTheDocument();
    expect(screen.getByText('Robin won')).toBeInTheDocument();
    expect(screen.queryByText('2. Computer')).toBeInTheDocument();
  });

  it('shows one game when it is chosen', async () => {
    show();
    await userEvent.click(await screen.findByRole('button', { name: 'Checkers' }));
    expect(screen.getAllByTestId('arcade-scores-person')).toHaveLength(1);
    expect(screen.getAllByTestId('arcade-match')).toHaveLength(1);
  });

  it('keeps the changes to administrators', async () => {
    show();
    await screen.findByTestId('arcade-scores');
    expect(screen.queryByRole('button', { name: 'Change Robin' })).toBeNull();
  });

  it('gives a guest a name, sending only what changed', async () => {
    show({ is_admin: true });
    const change = vi.spyOn(api, 'updateArcadePerson').mockResolvedValue({ success: true });
    await userEvent.click(await screen.findByRole('button', { name: 'Change Robin' }));
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    await userEvent.clear(screen.getByLabelText('Name'));
    await userEvent.type(screen.getByLabelText('Name'), 'Robin Hill');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(change).toHaveBeenCalledWith(2, { name: 'Robin Hill' }));
    await waitFor(() => expect(screen.queryByTestId('arcade-person-sheet')).toBeNull());
  });

  it('joins somebody with a new phone to who they were, and says so when it fails', async () => {
    show({ is_admin: true });
    const change = vi.spyOn(api, 'updateArcadePerson').mockRejectedValue(new Error('away'));
    await userEvent.click(await screen.findByRole('button', { name: 'Change Robin' }));
    await userEvent.selectOptions(screen.getByRole('combobox'), '1');
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(change).toHaveBeenCalledWith(2, { same_as: 1 }));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it.each([{ arcade_available: false }, { results: [], people: [] }])('stays away when there is nothing to show: %o', async (data) => {
    const ask = show(data);
    await waitFor(() => expect(ask).toHaveBeenCalled());
    expect(screen.queryByTestId('arcade-scores')).toBeNull();
  });
});
