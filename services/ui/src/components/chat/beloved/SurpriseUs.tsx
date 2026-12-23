import { useState, type ReactNode } from 'react';
import { motion, useReducedMotion } from 'framer-motion';
import { CalendarHeart, Heart, Shuffle } from 'lucide-react';
import { DATE_IDEAS } from '../../../lib/beloved/content';
import { Lily, Pomegranate } from './BelovedArt';

type Idea = (typeof DATE_IDEAS)[number];

const MOODS: { id: 'all' | Idea['kind']; label: string }[] = [
  { id: 'all', label: 'Anything' },
  { id: 'home', label: 'At home' },
  { id: 'out', label: 'Out' },
  { id: 'outdoors', label: 'Outdoors' },
  { id: 'serve', label: 'Serve together' },
  { id: 'faith', label: 'Faith' },
];

const action =
  'inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl bg-white/10 px-3 text-sm font-semibold text-[var(--site-text)] hover:bg-white/15 disabled:opacity-50';

/**
 * One idea picked for the couple. The card turns over to show it. Each side is laid out in the
 * page, one at a time, so the card is always as tall as what it says.
 */
export function SurpriseUs({ ideas, spouseName, busy, onSuggest, onPlan, planFormFor }: {
  ideas: Idea[];
  spouseName: string;
  busy: boolean;
  onSuggest: (idea: Idea) => void;
  onPlan: (idea: Idea) => void;
  /** The plan form, while it is open for this idea. */
  planFormFor: (idea: Idea) => ReactNode;
}) {
  const reduce = useReducedMotion();
  const [mood, setMood] = useState<(typeof MOODS)[number]['id']>('all');
  const [picked, setPicked] = useState<Idea | null>(null);
  const [turn, setTurn] = useState(0);
  const pool = mood === 'all' ? ideas : ideas.filter((idea) => idea.kind === mood);

  const shuffle = () => {
    // Never the same idea twice in a row.
    const others = pool.filter((idea) => idea.id !== picked?.id);
    const from = others.length ? others : pool;
    if (!from.length) return;
    setPicked(from[Math.floor(Math.random() * from.length)]);
    setTurn((n) => n + 1);
  };

  return (
    <section
      className="rounded-3xl border border-rose-300/20 bg-[var(--site-accent-soft)] p-4 text-center sm:p-6"
      aria-label="Surprise us"
      data-testid="beloved-surprise"
    >
      <motion.div
        key={turn}
        initial={reduce || turn === 0 ? false : { opacity: 0, transform: 'perspective(900px) rotateY(80deg)' }}
        animate={{ opacity: 1, transform: 'perspective(900px) rotateY(0deg)' }}
        transition={{ type: 'spring', stiffness: 140, damping: 17 }}
        aria-live="polite"
      >
        <div className="mb-2 flex items-center justify-center gap-3 text-[var(--site-text-muted)]" aria-hidden>
          <Lily size={22} /><Pomegranate size={22} /><Lily size={22} />
        </div>
        {picked ? (
          <>
            <h3 className="break-words font-serif text-2xl font-semibold text-[var(--site-text)]" data-testid="beloved-surprise-title">{picked.title}</h3>
            <p className="mx-auto mt-1.5 max-w-md break-words text-sm leading-relaxed text-[var(--site-text)]">{picked.detail}</p>
            <div className="mt-4 flex flex-wrap justify-center gap-2">
              <button type="button" disabled={busy} onClick={() => onSuggest(picked)} aria-label={`Suggest it to ${spouseName}`} data-testid="beloved-surprise-suggest" className={action}>
                <Heart size={14} aria-hidden /> Suggest it
              </button>
              <button type="button" disabled={busy} onClick={() => onPlan(picked)} data-testid="beloved-surprise-plan" className={action}>
                <CalendarHeart size={14} aria-hidden /> Plan it
              </button>
            </div>
            <div className="mx-auto max-w-md text-left">{planFormFor(picked)}</div>
          </>
        ) : (
          <>
            <h3 className="font-serif text-2xl font-semibold text-[var(--site-text)]">Surprise us</h3>
            <p className="mt-1.5 text-sm text-[var(--site-text)]">Pick a mood, turn the card, and say yes.</p>
          </>
        )}
      </motion.div>
      <div className="mt-4 flex flex-wrap justify-center gap-2" role="group" aria-label="Mood">
        {MOODS.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            aria-pressed={mood === id}
            onClick={() => setMood(id)}
            data-testid={`beloved-surprise-mood-${id}`}
            className={`min-h-11 rounded-full border px-3.5 text-sm font-medium transition-colors ${
              mood === id ? 'border-[var(--site-accent)] bg-[var(--site-accent-soft)] text-[var(--site-text)]' : 'border-rose-300/20 text-[var(--site-text-muted)] hover:bg-white/5'
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      <button
        type="button"
        disabled={!pool.length}
        onClick={shuffle}
        data-testid="beloved-surprise-shuffle"
        className="mt-3 inline-flex min-h-12 w-full max-w-xs items-center justify-center gap-2 rounded-2xl bg-[var(--site-accent)] px-5 font-semibold text-[var(--site-on-accent)] transition-transform active:scale-[0.98] disabled:opacity-50"
      >
        <Shuffle size={17} aria-hidden /> {picked ? 'Another one' : 'Surprise us'}
      </button>
    </section>
  );
}
