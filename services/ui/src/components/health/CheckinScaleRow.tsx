import { CHECKIN_WORDS } from '../../lib/healthHub';

/** One 1-5 answer in the morning check-in, five equal cells under a fixed label. */
export default function CheckinScaleRow({
  label,
  value,
  onChange,
  words,
  testId,
}: {
  label: string;
  value: number | null;
  onChange: (value: number) => void;
  words: string[];
  testId: string;
}) {
  return (
    <div className="flex items-center justify-between gap-2" data-testid={testId}>
      <span className="w-16 shrink-0 text-xs text-slate-400">{label}</span>
      <div className="grid min-w-0 max-w-[16rem] flex-1 grid-cols-5 gap-1" role="group" aria-label={label}>
        {[1, 2, 3, 4, 5].map((score) => (
          <button
            key={score}
            type="button"
            aria-pressed={value === score}
            aria-label={`${label}: ${words[score] ?? CHECKIN_WORDS[score]}`}
            onClick={() => onChange(score)}
            className={`h-9 min-w-9 rounded-lg border px-1 text-[11px] font-semibold transition-colors pointer-coarse:h-11 pointer-coarse:min-w-11 ${
              value === score
                ? 'border-purple-500/40 bg-purple-500/20 text-purple-200'
                : 'border-white/10 bg-white/[0.03] text-slate-400 hover:text-white'
            }`}
          >
            {score}
          </button>
        ))}
      </div>
    </div>
  );
}
