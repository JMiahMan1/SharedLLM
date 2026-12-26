import { useState } from 'react';
import { useMutation, useQuery } from '@tanstack/react-query';
import { Loader2, Megaphone, PartyPopper, Sparkles } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import { dayText } from '../../lib/clinicianDocument';
import { errorText } from '../../lib/errorText';
import type { CelebrationCard } from '../../types/api';
import { confirmDialog } from '../ui/confirmDialog';
import Modal from '../ui/Modal';

/** How far ahead the family sees a birthday or a season coming. */
const DAYS_AHEAD = 30;

function daysText(days: number): string {
  if (days === 0) return 'Today';
  return days === 1 ? 'Tomorrow' : `In ${days} days`;
}

/**
 * The next birthday, anniversary or season, beside the family's other tiles.
 * It is only there when something is coming up. Tapping it lists them all, with
 * a button to wish it aloud on the speakers and, where the household set up
 * lights for the day, one to put them on.
 */
export default function CelebrationWidget() {
  const [open, setOpen] = useState(false);
  const query = useQuery({
    queryKey: ['family-celebrations'],
    queryFn: () => api.getCelebrations(DAYS_AHEAD),
    staleTime: 10 * 60_000,
  });
  const act = useMutation({
    mutationFn: ({ card, action }: { card: CelebrationCard; action: 'announce' | 'decorate' }) => api.celebrate(card, action),
    onSuccess: (_, { action }) => toast.success(action === 'announce' ? 'Announced at home' : 'Decorations are on'),
    onError: (error) => toast.error(errorText(error, 'That did not work')),
  });

  const cards = query.data ?? [];
  const next = cards[0];
  if (!next) return null;

  const announce = async (card: CelebrationCard) => {
    const ok = await confirmDialog({
      title: 'Say this on the speakers at home?',
      body: card.announce.text,
      confirmLabel: 'Announce',
    });
    if (ok) act.mutate({ card, action: 'announce' });
  };

  const button = 'flex min-h-11 flex-1 items-center justify-center gap-2 rounded-xl px-3 text-sm font-semibold transition-colors disabled:opacity-50';

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        data-testid="family-widget-celebration"
        className="glass-panel group flex min-h-14 w-max min-w-[9.25rem] max-w-[min(18em,75vw)] shrink-0 snap-start items-center gap-2 rounded-2xl border border-white/10 p-2.5 text-left transition-all hover:border-purple-400/40 hover:bg-white/[0.04] sm:min-h-16 sm:min-w-[11rem] sm:gap-2.5 sm:p-3 lg:w-auto lg:min-w-0 lg:max-w-none"
      >
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-white/10 bg-slate-950/50 text-pink-300 sm:h-9 sm:w-9">
          <PartyPopper size={16} aria-hidden />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-xs font-semibold uppercase tracking-wider text-slate-400">Celebrate</span>
          <span className="mt-0.5 block text-sm font-bold leading-snug text-white">{next.name}</span>
          <span className="block text-xs leading-normal text-slate-400 sm:text-xs">{daysText(next.days_until)}</span>
        </span>
      </button>

      <Modal isOpen={open} onClose={() => setOpen(false)} title="Coming up to celebrate" size="lg">
        <ul className="space-y-3" data-testid="celebration-list">
          {cards.map((card) => (
            <li key={card.id} className="rounded-2xl border border-white/10 bg-white/[0.03] p-4">
              <p className="break-words font-bold text-white">{card.name}</p>
              <p className="mt-0.5 text-xs text-slate-400">{daysText(card.days_until)}, {dayText(card.date)}</p>
              <p className="mt-2 break-words text-sm leading-relaxed text-slate-300">{card.announce.text}</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={act.isPending}
                  onClick={() => void announce(card)}
                  className={`${button} bg-purple-500/20 text-purple-200 hover:bg-purple-500/30`}
                >
                  {act.isPending ? <Loader2 size={16} className="animate-spin" aria-hidden /> : <Megaphone size={16} aria-hidden />}
                  Announce
                </button>
                {card.decoration_scenes.length > 0 && (
                  <button
                    type="button"
                    disabled={act.isPending}
                    onClick={() => act.mutate({ card, action: 'decorate' })}
                    className={`${button} bg-white/5 text-slate-200 hover:bg-white/10`}
                  >
                    <Sparkles size={16} aria-hidden /> Decorate
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </Modal>
    </>
  );
}
