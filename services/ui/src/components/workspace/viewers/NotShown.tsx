import { FileQuestion } from 'lucide-react';

/** Says why there is nothing to see, instead of an empty screen. */
export function NotShown({ children }: { children: React.ReactNode }) {
  return (
    <div role="alert" className="flex h-full w-full flex-col items-center justify-center gap-3 p-6 text-center">
      <FileQuestion size={32} className="shrink-0 text-slate-500" />
      <p className="max-w-md text-sm leading-relaxed text-slate-300 [overflow-wrap:anywhere]">{children}</p>
    </div>
  );
}
