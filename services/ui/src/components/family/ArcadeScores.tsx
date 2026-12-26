import { useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronRight, Trophy } from 'lucide-react';
import toast from 'react-hot-toast';
import BottomSheet from '../ui/BottomSheet';
import { api } from '../../services/api';
import type { ArcadeFamilyMatch, ArcadeFamilyPerson } from '../../types/api';

const SCORES_KEY = ['arcade-family-scores'];
const GAME_NAMES: Record<string, string> = { jubilee: 'Jubilee', checkers: 'Checkers', party: 'Parable Party' };
const MEDALS = ['🥇', '🥈', '🥉'];
const FEW_MATCHES = 3;

const gameName = (game: string) => GAME_NAMES[game] ?? game;
const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

function matchDay(seconds: number): string {
  const day = new Date(seconds * 1000);
  const midnight = new Date();
  midnight.setHours(0, 0, 0, 0);
  if (day >= midnight) return 'Today';
  midnight.setDate(midnight.getDate() - 1);
  if (day >= midnight) return 'Yesterday';
  return day.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
}

interface Standing { person: ArcadeFamilyPerson; games: number; wins: number; place: number }

/** The scoreboard of one game, or of all together. The same wins and games share a place. */
function standings(people: ArcadeFamilyPerson[], game: string): Standing[] {
  const rows = people
    .map((person) => {
      const played = game === 'all' ? person : person.by_game[game];
      return { person, games: played?.games ?? 0, wins: played?.wins ?? 0, place: 0 };
    })
    .filter((row) => row.games > 0)
    .sort((a, b) => b.wins - a.wins || b.games - a.games || a.person.name.localeCompare(b.person.name));
  rows.forEach((row, i) => {
    const before = rows[i - 1];
    row.place = before && before.wins === row.wins && before.games === row.games ? before.place : i + 1;
  });
  return rows;
}

function PersonLine({ row, most }: { row: Standing; most: number }) {
  const medal = row.wins > 0 ? MEDALS[row.place - 1] : undefined;
  return (
    <>
      <span className={`w-7 shrink-0 text-center font-bold ${medal ? 'text-xl' : 'text-sm text-slate-400'}`}>
        {medal ? <span role="img" aria-label={`Place ${row.place}`}>{medal}</span> : row.place}
      </span>
      <span className="min-w-0 flex-1 text-left">
        <span className="flex flex-wrap items-center gap-x-2">
          <span className="min-w-0 break-words text-sm font-semibold text-slate-100">{row.person.name}</span>
          {row.person.kind === 'guest' && (
            <span className="rounded-full bg-sky-500/20 px-2 py-0.5 text-xs font-medium text-sky-200">Guest</span>
          )}
        </span>
        <span className="block text-sm text-slate-400">
          <span className="font-bold text-amber-200">{count(row.wins, 'win', 'wins')}</span> in {count(row.games, 'game', 'games')}
        </span>
        <span className="mt-1.5 block h-1.5 overflow-hidden rounded-full bg-white/10" aria-hidden="true">
          <span className="block h-full rounded-full bg-amber-300" style={{ width: `${most ? (row.wins / most) * 100 : 0}%` }} />
        </span>
      </span>
    </>
  );
}

function Match({ match }: { match: ArcadeFamilyMatch }) {
  const winners = match.players.filter((p) => p.won);
  return (
    <li className="rounded-xl border border-white/10 bg-white/5 p-3" data-testid="arcade-match">
      <p className="flex flex-wrap items-baseline justify-between gap-x-3 text-xs text-slate-400">
        <span className="font-semibold text-slate-300">{gameName(match.game)}</span>
        <span>{matchDay(match.ended_at)}</span>
      </p>
      <p className="mt-1 break-words text-sm font-semibold text-slate-100">
        {winners.length ? `${winners.map((p) => p.name).join(' and ')} won` : 'A draw'}
      </p>
      <ul className="mt-1.5 space-y-1">
        {match.players.map((player, i) => (
          <li key={i} className="flex items-baseline justify-between gap-3 text-sm text-slate-300">
            <span className="min-w-0 break-words">{player.place}. {player.name}</span>
            {player.score !== null && <span className="shrink-0 font-semibold tabular-nums">{player.score.toLocaleString()}</span>}
          </li>
        ))}
      </ul>
    </li>
  );
}

/** Admin: a guest gets a real name, becomes family, or turns out to be somebody with a new phone. */
function PersonForm({ person, others, onDone }: { person: ArcadeFamilyPerson; others: ArcadeFamilyPerson[]; onDone: () => void }) {
  const queryClient = useQueryClient();
  const [name, setName] = useState(person.name);
  const [kind, setKind] = useState(person.kind);
  const [sameAs, setSameAs] = useState('');
  const save = useMutation({
    mutationFn: () => api.updateArcadePerson(person.id, sameAs
      ? { same_as: Number(sameAs) }
      : { ...(name.trim() !== person.name && { name: name.trim() }), ...(kind !== person.kind && { kind }) }),
    onSuccess: () => {
      toast.success('Saved');
      void queryClient.invalidateQueries({ queryKey: SCORES_KEY });
      onDone();
    },
  });
  const changed = !!sameAs || (!!name.trim() && name.trim() !== person.name) || kind !== person.kind;
  const field = 'mt-1 min-h-11 w-full rounded-xl border border-white/10 bg-white/5 px-3 text-base text-slate-100 disabled:opacity-50';
  return (
    <form
      className="space-y-4"
      onSubmit={(event: FormEvent) => { event.preventDefault(); if (changed && name.trim()) save.mutate(); }}
    >
      <label className="block text-sm text-slate-300">
        Name
        <input className={field} value={name} maxLength={40} disabled={!!sameAs} onChange={(e) => setName(e.target.value)} />
      </label>
      <fieldset disabled={!!sameAs}>
        <legend className="text-sm text-slate-300">This person is</legend>
        <div className="mt-1 grid grid-cols-2 gap-2">
          {(['family', 'guest'] as const).map((value) => (
            <button
              key={value}
              type="button"
              aria-pressed={kind === value}
              onClick={() => setKind(value)}
              className={`min-h-11 rounded-xl border text-sm font-semibold disabled:opacity-50 ${kind === value ? 'border-amber-400/40 bg-amber-400/10 text-amber-200' : 'border-white/10 bg-white/5 text-slate-300'}`}
            >
              {value === 'family' ? 'Family' : 'A guest'}
            </button>
          ))}
        </div>
      </fieldset>
      {others.length > 0 && (
        <label className="block text-sm text-slate-300">
          Already on the list, with another phone?
          <select className={field} value={sameAs} onChange={(e) => setSameAs(e.target.value)}>
            <option value="">No</option>
            {others.map((other) => <option key={other.id} value={other.id}>Yes, this is {other.name}</option>)}
          </select>
          {sameAs && <span className="mt-1 block text-xs text-slate-400">Their games and wins are counted together from now on.</span>}
        </label>
      )}
      {save.isError && <p role="alert" className="text-sm text-rose-300">That could not be saved. Please try again.</p>}
      <button
        type="submit"
        disabled={!changed || save.isPending}
        className="min-h-12 w-full rounded-xl border border-amber-400/40 bg-amber-400/10 text-base font-semibold text-amber-200 disabled:opacity-50"
      >
        {save.isPending ? 'Saving' : 'Save'}
      </button>
    </form>
  );
}

/** Who won most, per game or altogether, and the last matches: family and guests. */
export default function ArcadeScores() {
  const { data } = useQuery({
    queryKey: SCORES_KEY,
    queryFn: () => api.getArcadeFamilyScores(),
    staleTime: 60_000,
    refetchInterval: 120_000,
  });
  const [game, setGame] = useState('all');
  const [allMatches, setAllMatches] = useState(false);
  const [editing, setEditing] = useState<ArcadeFamilyPerson | null>(null);

  // The game cards above already say when the games server is away.
  if (!data?.arcade_available || data.results.length === 0) return null;

  const { people, results } = data;
  const games = Object.keys(GAME_NAMES).filter((g) => people.some((p) => p.by_game[g]) || results.some((r) => r.game === g));
  const board = standings(people, game);
  const most = board[0]?.wins ?? 0;
  const matches = results.filter((r) => game === 'all' || r.game === game);

  return (
    <section className="glass-panel rounded-2xl border border-white/10 p-4 sm:p-5" data-testid="arcade-scores" aria-labelledby="arcade-scores-title">
      <h2 id="arcade-scores-title" className="flex items-center gap-2 text-base font-semibold text-slate-100">
        <Trophy size={18} className="text-amber-300" aria-hidden="true" /> Who won most
      </h2>
      {games.length > 1 && (
        <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="Choose a game">
          {['all', ...games].map((g) => (
            <button
              key={g}
              type="button"
              aria-pressed={game === g}
              onClick={() => { setGame(g); setAllMatches(false); }}
              className={`min-h-11 rounded-full border px-4 text-sm font-semibold ${game === g ? 'border-amber-400/40 bg-amber-400/10 text-amber-200' : 'border-white/10 bg-white/5 text-slate-300'}`}
            >
              {g === 'all' ? 'All games' : gameName(g)}
            </button>
          ))}
        </div>
      )}
      <div className="mt-3 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <ol className="space-y-2">
          {board.map((row) => (
            <li key={row.person.id} data-testid="arcade-scores-person">
              {data.is_admin ? (
                <button
                  type="button"
                  aria-label={`Change ${row.person.name}`}
                  onClick={() => setEditing(row.person)}
                  className="flex min-h-14 w-full items-center gap-3 rounded-xl border border-white/10 bg-white/5 px-3 py-2"
                >
                  <PersonLine row={row} most={most} />
                  <ChevronRight size={16} className="shrink-0 text-slate-400" aria-hidden="true" />
                </button>
              ) : (
                <div className="flex min-h-14 items-center gap-3 rounded-xl border border-white/10 bg-white/5 px-3 py-2">
                  <PersonLine row={row} most={most} />
                </div>
              )}
            </li>
          ))}
          {board.length === 0 && <li className="text-sm text-slate-400">Nobody has played this with their own phone yet.</li>}
        </ol>
        <div>
          <h3 className="mb-2 text-sm font-semibold text-slate-300">Last matches</h3>
          <ul className="space-y-2">
            {matches.slice(0, allMatches ? undefined : FEW_MATCHES).map((match, i) => <Match key={`${match.ended_at}-${i}`} match={match} />)}
          </ul>
          {matches.length > FEW_MATCHES && (
            <button
              type="button"
              aria-expanded={allMatches}
              onClick={() => setAllMatches(!allMatches)}
              className="mt-2 min-h-11 w-full rounded-xl border border-white/10 bg-white/5 text-sm font-semibold text-slate-300"
            >
              {allMatches ? 'Show fewer' : `Show all ${matches.length} matches`}
            </button>
          )}
        </div>
      </div>
      <BottomSheet open={!!editing} onClose={() => setEditing(null)} title={editing ? `Who is ${editing.name}?` : ''} testId="arcade-person-sheet">
        {editing && (
          <PersonForm
            key={editing.id}
            person={editing}
            others={people.filter((p) => p.id !== editing.id)}
            onDone={() => setEditing(null)}
          />
        )}
      </BottomSheet>
    </section>
  );
}
