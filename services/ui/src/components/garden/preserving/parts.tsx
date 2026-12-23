import { useState, type ReactNode } from 'react';
import { useMutation } from '@tanstack/react-query';
import { ArrowLeft, Bell, type LucideIcon } from 'lucide-react';
import { failureText } from '../../../lib/discoveredDevices';
import { field, quiet, strong } from './styles';

export function ToolHeader({ id, icon: Icon, tool, title, backLabel = 'Back to preservation tools', onBack }: {
  id: string; icon: LucideIcon; tool: string; title: string; backLabel?: string; onBack: () => void;
}) {
  return (
    <div className="flex items-center gap-3">
      <button type="button" onClick={onBack} className={`${quiet} w-12 shrink-0 px-0`} aria-label={backLabel}><ArrowLeft size={20} /></button>
      <div className="min-w-0">
        <h2 id={id} tabIndex={-1} className="flex items-center gap-2 text-sm text-purple-300 outline-none"><Icon size={16} /> {tool}</h2>
        <p className="text-xl font-bold text-white">{title}</p>
      </div>
    </div>
  );
}

export function Choice<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: readonly (readonly [T, string])[]; onChange: (value: T) => void;
}) {
  return (
    <fieldset className="min-w-0">
      <legend className="mb-1.5 text-sm text-slate-300">{label}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map(([id, text]) => (
          <button key={id} type="button" aria-pressed={value === id} onClick={() => onChange(id)} className={value === id ? strong : quiet}>{text}</button>
        ))}
      </div>
    </fieldset>
  );
}

/** A number with a choice of units. Gives the amount in the first unit, or null while it is not usable. */
export function Amount({ id, label, start, units, max, onChange }: {
  id: string; label: string; start: string; units: readonly (readonly [name: string, perFirstUnit: number])[]; max: number;
  onChange: (amount: number | null) => void;
}) {
  const [text, setText] = useState(start);
  const [unit, setUnit] = useState(units[0][0]);
  const read = (typed: string, name: string) => {
    const amount = /^\d*[.,]?\d+$/.test(typed.trim()) ? Number(typed.trim().replace(',', '.')) / (units.find(([n]) => n === name)?.[1] ?? 1) : 0;
    return amount > 0 && amount <= max ? amount : null;
  };
  const change = (typed: string, name: string) => { setText(typed); setUnit(name); onChange(read(typed, name)); };
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm text-slate-300">{label}</label>
      <div className="flex flex-wrap items-center gap-2">
        <input id={id} inputMode="decimal" value={text} onChange={(e) => change(e.target.value, unit)} className={`${field} max-w-20`} />
        {units.length === 1 ? <span className="text-sm text-slate-300">{unit}</span> : units.map(([name]) => (
          <button key={name} type="button" aria-pressed={unit === name} onClick={() => change(text, name)} className={unit === name ? strong : quiet}>{name}</button>
        ))}
      </div>
      {read(text, unit) === null && <p className="mt-2 text-sm text-amber-200" role="alert">Type a number above 0, up to {max} {units[0][0]}.</p>}
    </div>
  );
}

export function Answer({ title, lines }: { title: string; lines: string[] }) {
  return (
    <div className="rounded-2xl border border-purple-500/50 bg-purple-500/10 p-5 text-center" role="status">
      <p className="text-3xl font-bold text-white sm:text-5xl">{title}</p>
      {lines.map((line) => <p key={line} className="mt-1 text-base text-slate-200">{line}</p>)}
    </div>
  );
}

export function Problem({ error, retry }: { error: unknown; retry: () => void }) {
  return (
    <div className="rounded-2xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200" role="alert">
      <p>{failureText(error)}</p>
      <button type="button" className={`${quiet} mt-3`} onClick={retry}>Try again</button>
    </div>
  );
}

/** A button that sets a timer or reminder and says whether it worked. */
export function RemindButton({ label, set, icon: Icon = Bell, running, failed }: {
  label: string; set: () => Promise<{ scheduled: boolean }>; icon?: LucideIcon; running: string; failed: string;
}) {
  const remind = useMutation({ mutationFn: set });
  const broken = remind.isError || remind.data?.scheduled === false;
  return (
    <div>
      {!remind.data?.scheduled && (
        <button type="button" className={`${strong} text-left`} disabled={remind.isPending} onClick={() => remind.mutate()}>
          <Icon size={18} className="shrink-0" /> {label}
        </button>
      )}
      <p role="status" className={remind.data || broken ? 'mt-2 text-sm' : 'sr-only'}>
        {remind.data?.scheduled && <span className="text-emerald-300">{running}</span>}
        {broken && <span className="text-rose-200">{failed}</span>}
      </p>
    </div>
  );
}

/** Where a number comes from, with its addresses as links. */
export function Source({ children }: { children: string }) {
  const parts: ReactNode[] = children.split(/(https:\/\/[^\s)]+)/).map((part, n) => part.startsWith('https://')
    ? <a key={n} href={part} target="_blank" rel="noreferrer" className="inline-flex min-h-12 items-center break-all text-purple-300 underline underline-offset-4">{part.replace('https://', '')}</a>
    : part);
  return <p className="text-sm leading-relaxed text-slate-400">Source: {parts}</p>;
}
