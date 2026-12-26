import { useMemo, useState, type ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core';
import {
  SortableContext,
  arrayMove,
  rectSortingStrategy,
  sortableKeyboardCoordinates,
  useSortable,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { ArrowDown, ArrowUp, EyeOff, GripVertical, RotateCcw } from 'lucide-react';
import { api } from '../../services/api';
import {
  cardSpanClass,
  dashboardPayload,
  moveCardBy,
  resolveDashboard,
  setCardSize,
  setHidden,
} from '../../lib/healthDashboard';
import type {
  HealthCardSize,
  HealthDashboardCardKey,
  HealthDashboardItem,
  HealthProfile,
} from '../../types/api';

type CardRenderer =
  | ReactNode
  | ((item: HealthDashboardItem) => ReactNode);

export interface DashboardGridProps {
  /** The cards this phase can draw. Keys without a renderer stay out of the grid. */
  cards: Partial<Record<HealthDashboardCardKey, CardRenderer>>;
  /** Pass a profile to skip the fetch (tests and harnesses); undefined fetches it. */
  profile?: HealthProfile | null;
  /** Override persistence. Without it the layout is saved through the profile API. */
  onSave?: (layout: HealthDashboardItem[]) => Promise<unknown> | void;
  className?: string;
}

const SIZES: HealthCardSize[] = ['small', 'medium', 'large'];

function sameLayout(a: HealthDashboardItem[], b: HealthDashboardItem[]): boolean {
  return JSON.stringify(dashboardPayload(a)) === JSON.stringify(dashboardPayload(b));
}

/**
 * The customisable dashboard grid.
 *
 * Outside edit mode it is just the visible cards in the person's order. Editing
 * works on a draft, so a drag that goes wrong is undone by leaving the mode
 * without saving; Done persists the whole layout in one request. Reordering has
 * both a drag handle and up/down buttons, because a drag handle alone is not
 * usable with a keyboard or a screen reader.
 */
export default function DashboardGrid({
  cards,
  profile,
  onSave,
  className = '',
}: DashboardGridProps) {
  const queryClient = useQueryClient();
  const profileQuery = useQuery({
    queryKey: ['health-profile'],
    queryFn: () => api.getHealthProfile(),
    staleTime: 5 * 60_000,
    retry: false,
    enabled: profile === undefined,
  });

  const serverProfile = profile === undefined ? profileQuery.data : profile;
  const [layout, setLayout] = useState<HealthDashboardItem[] | null>(null);
  const [draft, setDraft] = useState<HealthDashboardItem[] | null>(null);
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const resolved = useMemo(
    () => resolveDashboard(layout ?? serverProfile?.dashboard),
    [layout, serverProfile],
  );
  const shown = editing ? (draft ?? resolved) : resolved;

  const available = useMemo(() => {
    const keys = new Set<HealthDashboardCardKey>();
    for (const [key, value] of Object.entries(cards)) {
      if (value != null) keys.add(key as HealthDashboardCardKey);
    }
    return keys;
  }, [cards]);

  const visible = useMemo(
    () => shown.filter((item) => !item.hidden && available.has(item.key)),
    [shown, available],
  );
  const hiddenAvailable = useMemo(
    () => shown.filter((item) => item.hidden && available.has(item.key)),
    [shown, available],
  );

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  const changeDraft = (change: (items: HealthDashboardItem[]) => HealthDashboardItem[]) => {
    setDraft((current) => change(current ?? resolved));
    setSaveError(null);
  };

  const enterEdit = () => {
    setDraft(resolved);
    setSaveError(null);
    setEditing(true);
  };

  const save = async () => {
    const next = draft ?? resolved;
    if (sameLayout(next, resolved)) {
      setDraft(null);
      setEditing(false);
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      if (onSave) {
        await onSave(next);
      } else {
        const saved = await api.updateHealthProfile({ dashboard: dashboardPayload(next) });
        queryClient.setQueryData(['health-profile'], saved);
      }
      setLayout(next);
      setDraft(null);
      setEditing(false);
    } catch {
      setSaveError('Your dashboard could not be saved. Try again.');
    } finally {
      setSaving(false);
    }
  };

  const onDragEnd = ({ active, over }: DragEndEvent) => {
    if (!over || active.id === over.id) return;
    const from = visible.findIndex((item) => item.key === active.id);
    const to = visible.findIndex((item) => item.key === over.id);
    if (from < 0 || to < 0) return;
    const nextVisible = arrayMove(visible, from, to);
    // Rebuild from the draft order so hidden cards keep their places.
    const positions = new Map(nextVisible.map((item, index) => [item.key, index]));
    const next = [...(draft ?? resolved)];
    const visibleSlots = next
      .map((item, index) => (positions.has(item.key) ? index : -1))
      .filter((index) => index >= 0);
    visibleSlots.forEach((slot, index) => {
      next[slot] = nextVisible[index];
    });
    changeDraft(() => next);
  };

  const move = (key: HealthDashboardCardKey, direction: -1 | 1) => {
    changeDraft((items) => moveCardBy(items, key, direction, available));
  };

  const toggle = (key: HealthDashboardCardKey, hidden: boolean) => {
    changeDraft((items) => setHidden(items, key, hidden));
  };

  const resize = (key: HealthDashboardCardKey, size: HealthCardSize) => {
    changeDraft((items) => setCardSize(items, key, size));
  };

  const renderCard = (item: HealthDashboardItem): ReactNode => {
    const card = cards[item.key];
    return typeof card === 'function' ? card(item) : card;
  };

  return (
    <section className={`min-w-0 ${className}`} aria-label="Health dashboard" data-testid="dashboard-grid">
      <div className="flex items-end justify-between gap-2">
        <h2 className="text-lg font-semibold tracking-tight text-white sm:text-xl">Pinned</h2>
        {editing ? (
          <button
            type="button"
            onClick={() => void save()}
            disabled={saving}
            className="glass-button min-h-11 px-4 text-xs disabled:opacity-50"
          >
            {saving ? 'Saving' : 'Done'}
          </button>
        ) : (
          <button
            type="button"
            onClick={enterEdit}
            disabled={profile === undefined && profileQuery.isPending}
            aria-pressed={editing}
            className="glass-button min-h-11 px-4 text-xs disabled:opacity-50 pointer-coarse:min-h-11"
          >
            Edit
          </button>
        )}
      </div>

      {editing && (
        <p className="mt-1 text-xs text-slate-500">
          Drag a card, or use its up and down buttons, to change the order. Choose a size, then Done to save.
        </p>
      )}

      {saveError && (
        <p role="alert" className="mt-2 text-xs text-amber-300">
          {saveError}
        </p>
      )}

      <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
        <SortableContext items={visible.map((item) => item.key)} strategy={rectSortingStrategy}>
          <div className="mt-3 grid grid-cols-1 gap-3 sm:gap-4 lg:grid-cols-2 xl:grid-cols-4" data-testid="dashboard-cards">
            {visible.map((item, index) => (
              <SortableCard
                key={item.key}
                item={item}
                editing={editing}
                saving={saving}
                first={index === 0}
                last={index === visible.length - 1}
                onMove={move}
                onHide={(key) => toggle(key, true)}
                onResize={resize}
              >
                {renderCard(item)}
              </SortableCard>
            ))}
          </div>
        </SortableContext>
      </DndContext>

      {visible.length === 0 && (
        <p className="mt-3 text-xs text-slate-500" data-testid="dashboard-empty">
          No cards to show yet.
        </p>
      )}

      {editing && hiddenAvailable.length > 0 && (
        <div className="mt-4" data-testid="hidden-cards">
          <h3 id="hidden-cards-heading" className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Hidden cards
          </h3>
          <ul className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-3" aria-labelledby="hidden-cards-heading">
            {hiddenAvailable.map((item) => (
              <li key={item.key}>
                <button
                  type="button"
                  onClick={() => toggle(item.key, false)}
                  disabled={saving}
                  aria-label={`Show ${item.label ?? item.key}`}
                  className="glass-button flex min-h-11 w-full items-center justify-between gap-2 px-3 text-xs disabled:opacity-50"
                >
                  <span className="break-words [overflow-wrap:anywhere]">{item.label ?? item.key}</span>
                  <RotateCcw size={14} aria-hidden className="shrink-0 text-slate-400" />
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function SortableCard({
  item,
  editing,
  saving,
  first,
  last,
  onMove,
  onHide,
  onResize,
  children,
}: {
  item: HealthDashboardItem;
  editing: boolean;
  saving: boolean;
  first: boolean;
  last: boolean;
  onMove: (key: HealthDashboardCardKey, direction: -1 | 1) => void;
  onHide: (key: HealthDashboardCardKey) => void;
  onResize: (key: HealthDashboardCardKey, size: HealthCardSize) => void;
  children: ReactNode;
}) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } =
    useSortable({ id: item.key, disabled: !editing || saving });
  const label = item.label ?? item.key;

  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={`min-w-0 ${cardSpanClass(item.size)} ${isDragging ? 'relative z-10' : ''}`}
      data-testid={`dashboard-card-${item.key}`}
    >
      {editing && (
        <div className="mb-1 flex flex-wrap items-center justify-between gap-1 rounded-xl border border-white/10 bg-black/30 p-1">
          <div className="flex items-center gap-1">
            <button
              type="button"
              ref={setActivatorNodeRef}
              {...attributes}
              {...listeners}
              disabled={saving}
              aria-label={`Reorder ${label}`}
              className="flex h-11 w-9 touch-none items-center justify-center rounded-lg text-slate-400 hover:bg-white/5 hover:text-slate-200 active:cursor-grabbing disabled:opacity-40"
            >
              <GripVertical size={16} aria-hidden />
            </button>
            <button
              type="button"
              onClick={() => onMove(item.key, -1)}
              disabled={saving || first}
              aria-label={`Move ${label} up`}
              className="flex h-11 w-9 items-center justify-center rounded-lg text-slate-400 hover:bg-white/5 hover:text-slate-200 disabled:opacity-30"
            >
              <ArrowUp size={16} aria-hidden />
            </button>
            <button
              type="button"
              onClick={() => onMove(item.key, 1)}
              disabled={saving || last}
              aria-label={`Move ${label} down`}
              className="flex h-11 w-9 items-center justify-center rounded-lg text-slate-400 hover:bg-white/5 hover:text-slate-200 disabled:opacity-30"
            >
              <ArrowDown size={16} aria-hidden />
            </button>
          </div>
          <button
            type="button"
            onClick={() => onHide(item.key)}
            disabled={saving}
            aria-label={`Hide ${label}`}
            className="flex h-11 w-9 items-center justify-center rounded-lg text-slate-400 hover:bg-white/5 hover:text-slate-200 disabled:opacity-40"
          >
            <EyeOff size={16} aria-hidden />
          </button>
        </div>
      )}

      <div className={`h-full ${editing ? 'pointer-events-none opacity-70' : ''}`} inert={editing ? true : undefined}>
        {children}
      </div>

      {editing && (
        <div className="mt-1 flex items-center justify-end gap-1 rounded-xl border border-white/10 bg-black/30 p-1">
          <span className="mr-auto pl-1 text-xs uppercase tracking-wider text-slate-500">Size</span>
          {SIZES.map((size) => (
            <button
              key={size}
              type="button"
              onClick={() => onResize(item.key, size)}
              disabled={saving}
              aria-label={`${label} size ${size}`}
              aria-pressed={item.size === size}
              className={`min-h-11 rounded-lg px-2 text-xs capitalize ${
                item.size === size
                  ? 'bg-white/15 font-semibold text-white'
                  : 'text-slate-400 hover:bg-white/5 hover:text-slate-200'
              } disabled:opacity-40`}
            >
              {size}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
