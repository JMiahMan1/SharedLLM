import { useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, Plus, Star, Sun, Moon, Trash2, User, Users } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { useWidgetData } from '../../hooks/useWidgetData';
import { useDarkModeSync } from '../../hooks/useDarkModeSync';
import { useHaptics } from '../../hooks/useHaptics';
import { WidgetCard } from './WidgetCard';
import { api } from '../../services/api';
import { hasChoresFor, type ChoreScope } from '../../lib/choreScope';
import { canManageChores } from '../../lib/chores';
import { useChoreRemoval } from '../../hooks/useChoreRemoval';
import Modal from '../ui/Modal';
import AddChoreForm from '../chores/AddChoreForm';
import type { ChoreItem, IWidgetProps } from '../../types/widget';
import toast from 'react-hot-toast';
import { PLANNER_DARK, PLANNER_LIGHT, textOn } from '../../themes/plannerPalette';

type ChoresPayload = {
  chores: ChoreItem[];
  assignee_meta?: Record<string, string>;
};



/** Deterministic fallback color when Skylight provides no category color. */
function colorForName(name: string): string {
  let hash = 0;
  for (let i = 0; i < name.length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash);
  const hue = Math.abs(hash) % 360;
  return `hsl(${hue}, 62%, 55%)`;
}

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase() ?? '')
    .join('');
}

/** Heuristic routine grouping from the chore's start time (mirrors OpenSkyLight). */
function routineOf(chore: ChoreItem): 'morning' | 'evening' | 'anytime' {
  const t = chore.start_time;
  if (!t) return 'anytime';
  const h = parseInt(t.split(':')[0], 10);
  if (Number.isNaN(h)) return 'anytime';
  if (h < 12) return 'morning';
  if (h >= 17) return 'evening';
  return 'anytime';
}

function StarBadge({ count }: { count: number }) {
  return (
    <span
      className="inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-sm font-extrabold"
      style={{ background: 'var(--os-sun-soft)', color: 'var(--os-ember-deep)' }}
    >
      <Star size={14} aria-hidden />
      {count}
    </span>
  );
}

const ChoresProgressWidget = ({ settingsButton }: IWidgetProps) => {
  const { user } = useAuth();
  const { isDark } = useDarkModeSync();
  const { trigger } = useHaptics();
  const [completedOverrides, setCompletedOverrides] = useState<Record<string, boolean>>({});
  const [completingIds, setCompletingIds] = useState<Set<string>>(new Set());
  // An admin is a family member first: they get the whole frame by default and
  // can narrow to their own chores. Everyone else only ever sees their own.
  const [scope, setScope] = useState<ChoreScope>('all');
  // Remembered from the unfiltered fetch so the "my chores" toggle stays put
  // while it is showing the narrowed list -- otherwise switching to "me" would
  // hide the only control that switches back.
  const [familyChores, setFamilyChores] = useState<ChoreItem[]>([]);
  // Parents run the chore chart from here too: add (for anyone, or from a
  // person's column) and, in the full view, remove (docs/ACHIEVEMENTS.md).
  const manager = canManageChores(user);
  const [adding, setAdding] = useState<{ person?: string } | null>(null);
  const removal = useChoreRemoval();
  const members = useQuery({
    queryKey: ['skylight-members'],
    queryFn: () => api.getSkylightMembers(),
    enabled: manager && Boolean(adding) && !adding?.person,
    staleTime: 10 * 60 * 1000,
    retry: false,
  });

  const fetchChores = async (): Promise<ChoresPayload> => {
    if (!user?.username) {
      throw new Error('No user logged in');
    }

    const resp = (await api.getSkylightChores('today', scope === 'me' ? 'me' : undefined)) as {
      status: string;
      message?: string;
      chores?: ChoreItem[];
      assignee_meta?: Record<string, string>;
    };

    if (resp.status !== 'SUCCESS') {
      throw new Error(resp.message || 'Failed to fetch chores');
    }

    // Each chore carries its assignee (the Skylight `category` label, i.e. the
    // family member's name) and that category's color. The gateway scopes the
    // result to the logged-in user (admins get the whole family frame unless
    // they ask for their own), and any member can toggle.
    const chores = resp.chores || [];
    if (scope === 'all') setFamilyChores(chores);
    return { chores, assignee_meta: resp.assignee_meta || {} };
  };

  const { data = { chores: [], assignee_meta: {} }, isLoading, error, refetch } =
    useWidgetData<ChoresPayload>(
      ['skylight-chores', user?.username || '', scope],
      fetchChores,
      300000,
    );

  // The toggle is only worth offering to an admin who actually has chores of
  // their own on the board; "my chores" would otherwise be a dead end.
  const knownChores = scope === 'me' ? familyChores : data.chores;
  const showScopeToggle = Boolean(user?.is_admin) && hasChoresFor(knownChores, user?.username ?? '');

  const assigneeMeta = data.assignee_meta ?? {};

  const localChores = useMemo(() => {
    const chores = data.chores ?? [];
    return chores.map((chore) => {
      if (chore.id in completedOverrides) {
        return { ...chore, completed: completedOverrides[chore.id] };
      }
      return chore;
    });
  }, [data.chores, completedOverrides]);

  // Group chores by their assignee (Skylight `category` label).
  const assigneeGroups = useMemo(() => {
    const groups: Record<string, ChoreItem[]> = {};
    for (const chore of localChores) {
      const key =
        chore.assignees && chore.assignees.length > 0 ? chore.assignees.join(', ') : 'Unassigned';
      if (!groups[key]) groups[key] = [];
      groups[key].push(chore);
    }
    return groups;
  }, [localChores]);

  const colorForAssignee = (name: string) => assigneeMeta[name] || colorForName(name);

  const choreAssignees = (chore: ChoreItem): string[] =>
    chore.assignees && chore.assignees.length > 0 ? chore.assignees : ['Unassigned'];

  /** Overlapping mini initials avatars so each chore row shows its owner(s). */
  const AssigneeAvatars = ({ names, size = 24 }: { names: string[]; size?: number }) => (
    <span
      className="flex shrink-0 items-center"
      title={`Assigned to ${names.join(', ')}`}
      aria-label={`Assigned to ${names.join(', ')}`}
    >
      {names.slice(0, 3).map((n, i) => {
        const color = n === 'Unassigned' ? '#64748b' : colorForAssignee(n);
        return (
          <span
            key={n}
            className="flex items-center justify-center rounded-full border border-slate-800 font-extrabold"
            style={{
              width: size,
              height: size,
              marginLeft: i === 0 ? 0 : -size * 0.3,
              background: color,
              color: textOn(color),
              fontSize: Math.max(12, size * 0.4),
              zIndex: names.length - i,
            }}
          >
            {n === 'Unassigned' ? <User size={size * 0.55} aria-hidden /> : initials(n)}
          </span>
        );
      })}
    </span>
  );

  const queryClient = useQueryClient();
  const handleToggleComplete = async (chore: ChoreItem) => {
    if (!user?.username) return;

    const newStatus = !chore.completed;
    setCompletedOverrides((prev) => ({ ...prev, [chore.id]: newStatus }));
    setCompletingIds((prev) => new Set(prev).add(chore.id));

    try {
      const resp = newStatus
        ? await api.completeSkylightChore(chore.id)
        : await api.uncompleteSkylightChore(chore.id);

      if (resp.status !== 'SUCCESS') {
        setCompletedOverrides((prev) => ({ ...prev, [chore.id]: !newStatus }));
        toast.error(resp.message || 'Failed to update chore');
      } else {
        // Server is now authoritative; drop the optimistic override once the
        // fresh list is in, so the UI can't get stuck out of sync if the chore
        // changes elsewhere. Dropping it before the refetch landed flicked the
        // checkbox back to its old state for a moment.
        await refetch();
        // A chore ticked off can lift "chores first" on the phone and waits for a parent's OK.
        void queryClient.invalidateQueries({ queryKey: ['screen-time'] });
        void queryClient.invalidateQueries({ queryKey: ['chore-checks'] });
        setCompletedOverrides((prev) => {
          const next = { ...prev };
          delete next[chore.id];
          return next;
        });
      }
    } catch {
      setCompletedOverrides((prev) => ({ ...prev, [chore.id]: !newStatus }));
      toast.error('Failed to sync chore state');
    } finally {
      setCompletingIds((prev) => {
        const next = new Set(prev);
        next.delete(chore.id);
        return next;
      });
    }
  };

  const completedCount = localChores.filter((c) => c.completed).length;
  const totalCount = localChores.length;
  const progress = totalCount > 0 ? (completedCount / totalCount) * 100 : 0;
  const allCompleted = totalCount > 0 && completedCount === totalCount;

  const renderExpandedChore = (chore: ChoreItem, color: string) => (
    <div key={chore.id} className="flex items-center gap-1">
    <button
      type="button"
      onClick={() => handleToggleComplete(chore)}
      disabled={completingIds.has(chore.id)}
      className="flex min-w-0 flex-1 items-center gap-3 rounded-2xl p-3 text-left shadow-[var(--os-shadow)] transition disabled:opacity-60"
      style={{ background: 'var(--os-card)' }}
    >
      <span
        className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full border-[3px] transition-colors"
        style={{ borderColor: color, backgroundColor: chore.completed ? color : 'transparent' }}
      >
        {chore.completed && <Check size={24} style={{ color: textOn(color) }} />}
      </span>
      <span
        className={`min-w-0 flex-1 text-lg font-bold [overflow-wrap:anywhere] ${chore.completed ? 'line-through' : ''}`}
        style={{ color: chore.completed ? 'var(--os-ink-faint)' : 'var(--os-ink)' }}
      >
        {chore.emoji_icon ? `${chore.emoji_icon} ` : ''}
        {chore.title}
      </span>
      {(!chore.assignees || chore.assignees.length !== 1) && (
        <AssigneeAvatars names={choreAssignees(chore)} size={26} />
      )}
      {chore.reward ? <StarBadge count={chore.reward} /> : null}
    </button>
    {manager && (
      <button
        type="button"
        onClick={() => removal.ask(chore)}
        disabled={removal.busy}
        aria-label={`Remove ${chore.title}`}
        data-testid="chore-remove"
        className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl transition hover:bg-black/5 disabled:opacity-50"
        style={{ color: 'var(--os-ink-faint)' }}
      >
        <Trash2 size={18} aria-hidden />
      </button>
    )}
    </div>
  );

  const renderPersonColumn = (name: string, groupChores: ChoreItem[], color: string) => {
    const doneCount = groupChores.filter((c) => c.completed).length;
    const earned = groupChores
      .filter((c) => c.completed)
      .reduce((sum, c) => sum + (c.reward || 0), 0);
    const groups = [
      { key: 'morning', label: 'Morning', Icon: Sun, items: groupChores.filter((c) => routineOf(c) === 'morning') },
      { key: 'anytime', label: null, Icon: null, items: groupChores.filter((c) => routineOf(c) === 'anytime') },
      { key: 'evening', label: 'Evening', Icon: Moon, items: groupChores.filter((c) => routineOf(c) === 'evening') },
    ].filter((g) => g.items.length > 0);

    return (
      <div
        key={name}
        className="flex w-full shrink-0 flex-col rounded-[1.25rem] p-3 md:w-80 md:shrink-0"
        style={{ background: 'var(--os-paper-deep)' }}
      >
        <div className="mb-3 flex items-center gap-3">
          <span
            className="flex h-12 w-12 items-center justify-center rounded-full text-base font-extrabold"
            style={{ background: color, color: textOn(color) }}
          >
            {initials(name)}
          </span>
          <div className="min-w-0 flex-1">
            <div className="text-xl font-bold [overflow-wrap:anywhere]" style={{ color: 'var(--os-ink)' }}>
              {name}
            </div>
            <div className="text-sm font-bold" style={{ color: 'var(--os-ink-faint)' }}>
              {doneCount}/{groupChores.length} done
            </div>
          </div>
          <StarBadge count={earned} />
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto">
          {groups.map((g) => (
            <div key={g.key} className="flex flex-col gap-2">
              {g.label && (
                <div
                  className="mt-1 flex items-center gap-1.5 px-1 text-sm font-extrabold uppercase tracking-wide"
                  style={{ color: 'var(--os-ink-faint)' }}
                >
                  {g.Icon ? <g.Icon size={15} /> : null}
                  {g.label}
                </div>
              )}
              {g.items.map((c) => renderExpandedChore(c, color))}
            </div>
          ))}
          {manager && name !== 'Unassigned' && (
            <button
              type="button"
              onClick={() => setAdding({ person: name })}
              data-testid="chore-add-for"
              className="mt-1 flex min-h-11 items-center justify-center gap-1.5 rounded-2xl border-2 border-dashed text-sm font-bold transition hover:bg-black/5"
              style={{ borderColor: 'var(--os-line)', color: 'var(--os-ink-faint)' }}
            >
              <Plus size={16} aria-hidden /> Add for {name}
            </button>
          )}
        </div>
      </div>
    );
  };

  /** Parents: a button that opens the add-chore sheet (for anyone on the chart). */
  const addButton = (tone: 'planner' | 'card') =>
    manager ? (
      <button
        type="button"
        onClick={() => setAdding({})}
        data-testid="chore-add"
        className={
          tone === 'planner'
            ? 'inline-flex min-h-11 items-center gap-1.5 rounded-xl px-3 text-sm font-bold transition hover:bg-black/5'
            : 'flex min-h-11 w-full shrink-0 items-center justify-center gap-1.5 rounded-lg border border-dashed border-slate-600/60 text-sm text-slate-300 transition hover:border-slate-400 hover:text-white'
        }
        style={tone === 'planner' ? { color: 'var(--os-ember-deep)', background: 'var(--os-ember-soft)' } : undefined}
      >
        <Plus size={15} aria-hidden /> Add chore
      </button>
    ) : null;

  // Above the full-screen view too: portalled to the body, outside the planner palette.
  const dialogs = createPortal(
    <>
      <Modal isOpen={Boolean(adding)} onClose={() => setAdding(null)} size="md"
        title={adding?.person ? `New chore for ${adding.person}` : 'New chore'}>
        <div className="p-4 sm:p-5">
          {adding && (
            adding.person ? (
              <AddChoreForm person={adding.person} personName={adding.person} autoFocus onAdded={() => setAdding(null)} />
            ) : members.isError ? (
              <p className="text-sm text-amber-300">The Skylight chore chart could not be read right now.</p>
            ) : members.isLoading ? (
              <div className="h-24 skeleton rounded-xl" aria-hidden />
            ) : (
              <AddChoreForm
                people={(members.data ?? []).map((m) => ({ value: m.label, label: m.label, color: m.color }))}
                autoFocus
                onAdded={() => setAdding(null)}
              />
            )
          )}
        </div>
      </Modal>
      <Modal isOpen={Boolean(removal.pendingId)} onClose={removal.cancel} size="sm" title="Remove chore">
        <div className="p-4 sm:p-5">{removal.prompt}</div>
      </Modal>
    </>,
    document.body,
  );

  const renderExpanded = () => {
    if (totalCount === 0) {
      return (
        <div className="osk-chores flex h-full flex-col items-center justify-center text-center">
          <p className="text-lg font-semibold" style={{ color: 'var(--os-ink)' }}>
            No chores assigned
          </p>
          <p className="text-sm" style={{ color: 'var(--os-ink-faint)' }}>
            All clear for today!
          </p>
          {manager && <div className="mt-4">{addButton('planner')}</div>}
        </div>
      );
    }

    const names = Object.keys(assigneeGroups);
    return (
      <>
        {/* Dark paper is a faint tint (3% white), so the full view needs the app's dark base under it or the dashboard shows through. */}
        <style>{`.osk-overlay{${isDark ? PLANNER_DARK : PLANNER_LIGHT}--wc-ink:var(--os-ink);--wc-ink-faint:var(--os-ink-faint);--wc-ink-strong:var(--os-ink);--wc-border:var(--os-line);--wc-hover:var(--os-paper-deep);background:${isDark ? 'linear-gradient(var(--os-paper),var(--os-paper)),rgba(2,6,23,0.98)' : 'var(--os-paper)'}!important;backdrop-filter:blur(24px);}`}</style>
        <div className="osk-chores flex h-full flex-col">
          <div className="mb-4 flex shrink-0 flex-wrap items-end gap-x-4 gap-y-2">
            <div className="flex-1 min-w-0">
              <div className="text-3xl font-bold" style={{ color: 'var(--os-ink)' }}>
                Today&apos;s Chores
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-3">
              <div className="text-sm font-bold" style={{ color: 'var(--os-ink-faint)' }}>
                {completedCount}/{totalCount} done
              </div>
              {renderScopeToggle()}
              {addButton('planner')}
            </div>
          </div>
          <div className="flex min-h-0 flex-1 flex-wrap content-start items-start gap-4 overflow-y-auto pb-2">
            {names.map((name) => renderPersonColumn(name, assigneeGroups[name], colorForAssignee(name)))}
          </div>
        </div>
      </>
    );
  };

  const renderCompactChore = (chore: ChoreItem) => (
    <button
      key={chore.id}
      onClick={() => handleToggleComplete(chore)}
      disabled={completingIds.has(chore.id)}
      className={`w-full flex items-center gap-3 p-3 rounded-lg transition-all ${
        chore.completed
          ? 'bg-emerald-500/10 border border-emerald-500/30'
          : 'bg-slate-800/50 border border-slate-700/50 hover:border-slate-600/50'
      }`}
    >
      <div
        className={`w-5 h-5 rounded-md border-2 flex items-center justify-center shrink-0 transition-colors ${
          chore.completed ? 'bg-emerald-500 border-emerald-500' : 'border-slate-500'
        }`}
      >
        {chore.completed && (
          <svg className="w-3 h-3 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={3}>
            <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
          </svg>
        )}
      </div>

      <div className="flex-1 text-left min-w-0">
        <p className={`text-sm min-w-0 [overflow-wrap:anywhere] ${chore.completed ? 'text-slate-400 line-through' : 'text-white'}`}>
          {chore.emoji_icon ? `${chore.emoji_icon} ` : ''}
          {chore.title}
        </p>
        {chore.reward ? (
          <p className="text-xs text-yellow-400">
            &#11088; {chore.reward} point{chore.reward > 1 ? 's' : ''}
          </p>
        ) : null}
      </div>
      <AssigneeAvatars names={choreAssignees(chore)} size={22} />
    </button>
  );

  const renderScopeToggle = () => {
    if (!showScopeToggle) return null;
    const options: Array<{ id: ChoreScope; label: string; sr: string; Icon: typeof Users }> = [
      { id: 'all', label: 'Everyone', sr: "everyone's chores", Icon: Users },
      { id: 'me', label: 'Me', sr: 'my chores', Icon: User },
    ];
    return (
      <div
        data-testid="chores-scope-toggle"
        role="group"
        aria-label="Whose chores to show"
        className="flex items-center justify-end gap-1 mb-1 shrink-0"
      >
        {options.map((o) => {
          const active = o.id === scope;
          return (
            <button
              key={o.id}
              type="button"
              aria-pressed={active}
              data-testid={`chores-scope-${o.id}`}
              onClick={() => {
                trigger('light');
                setScope(o.id);
              }}
              className={
                active
                  ? 'inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-xs font-bold border pointer-coarse:min-h-11'
                  : 'inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-xs font-semibold hover:bg-white/5 pointer-coarse:min-h-11'
              }
              style={
                active
                  ? {
                      background: 'var(--os-ember-soft)',
                      borderColor: 'var(--os-ember)',
                      color: 'var(--os-ember-deep)',
                    }
                  : { color: 'var(--os-ink-faint)', borderColor: 'transparent' }
              }
            >
              <o.Icon size={12} aria-hidden />
              <span aria-hidden="true">{o.label}</span>
              <span className="sr-only">{o.sr}</span>
            </button>
          );
        })}
      </div>
    );
  };

  const renderCompact = () =>
    totalCount === 0 ? (
      <div className="flex flex-col items-center justify-center text-center h-full">
        <p className="text-sm text-slate-400">No chores assigned</p>
        <p className="text-xs text-slate-500">All clear for today!</p>
        {manager && <div className="mt-3 w-full max-w-56">{addButton('card')}</div>}
      </div>
    ) : (
      // justify-between pushed the ring to the top and the list to the bottom,
      // leaving ~600px of dead space in the middle of a tall card. Stack from the
      // top and let the list take what is left, so the two stay together at any
      // card height.
      <div className="flex flex-col h-full">
        {renderScopeToggle()}
        <div className="relative w-20 h-20 mx-auto mb-5 shrink-0">
          <svg className="w-20 h-20 -rotate-90" viewBox="0 0 36 36">
            <path
              d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831"
              fill="none"
              stroke="rgba(71, 85, 105, 0.3)"
              strokeWidth="3"
            />
            <path
              d="M18 2.0845 a 15.9155 15.9155 0 0 1 0 31.831 a 15.9155 15.9155 0 0 1 0 -31.831"
              fill="none"
              stroke="url(#progressGradient)"
              strokeWidth="3"
              strokeDasharray={`${progress}, 100`}
              strokeLinecap="round"
              className="transition-all duration-500"
            />
            <defs>
              <linearGradient id="progressGradient" x1="0%" y1="0%" x2="100%" y2="100%">
                <stop offset="0%" stopColor="var(--site-accent)" />
                <stop offset="50%" stopColor="var(--site-accent)" stopOpacity="0.85" />
                <stop offset="100%" stopColor="var(--site-accent)" />
              </linearGradient>
            </defs>
          </svg>
          <div className="absolute inset-0 flex items-center justify-center">
            <span className="text-lg font-bold text-white">{Math.round(progress)}%</span>
          </div>
        </div>

        {allCompleted && (
          <div className="text-center mb-4 shrink-0">
            <span className="text-xs text-emerald-400 font-semibold">All chores completed! &#127881;</span>
          </div>
        )}

        <div className="space-y-2 pr-1 flex-1 min-h-0 overflow-y-auto">
          {localChores.map(renderCompactChore)}
        </div>
        {manager && <div className="mt-2 shrink-0">{addButton('card')}</div>}
      </div>
    );

  return (
    <>
    {dialogs}
    <WidgetCard
      title="Today's Chores"
      isLoading={isLoading}
      error={error}
      onRetry={refetch}
      settingsButton={settingsButton}
      isExpandable={true}
      icon="🧹"
      expandedClassName="osk-overlay"
      actions={
        <span className="text-xs whitespace-nowrap" style={{ color: 'var(--wc-ink-faint, var(--site-text-muted))' }}>
          {/* The ring already shows the percentage; repeating it here left
              the title three letters wide on a phone. */}
          {completedCount}/{totalCount} done
        </span>
      }
      expandedChildren={renderExpanded()}
    >
      {renderCompact()}
    </WidgetCard>
    </>
  );
};

export default ChoresProgressWidget;
