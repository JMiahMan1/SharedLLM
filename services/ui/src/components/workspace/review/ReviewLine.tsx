export type DiffLineKind = 'add' | 'del' | 'context';

export default function ReviewLine({
  kind,
  text,
}: {
  kind: DiffLineKind;
  text: string;
}) {
  const sign = kind === 'add' ? '+' : kind === 'del' ? '−' : ' ';
  const signColor = kind === 'add' ? 'text-emerald-300' : kind === 'del' ? 'text-rose-300' : 'text-slate-500';
  const textColor = kind === 'add' ? 'text-emerald-50' : kind === 'del' ? 'text-rose-50' : 'text-slate-200';
  const bg = kind === 'add' ? 'bg-emerald-950/40' : kind === 'del' ? 'bg-rose-950/40' : '';
  return (
    <div className={`font-mono text-[13px] leading-6 px-3 py-0.5 whitespace-pre ${bg} ${textColor}`}>
      <span className={`inline-block w-4 select-none ${signColor}`} aria-hidden="true">{sign}</span>
      <span>{text || ' '}</span>
    </div>
  );
}
