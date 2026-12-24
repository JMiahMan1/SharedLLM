import { CheckCircle2, Loader2, XCircle } from 'lucide-react';
import type { MailProtocolResult } from '../../lib/mail';

/** What each mail server said, one block per protocol, with what to do about a problem. */
export default function MailTestResults({ results, busy, waiting = 'Checking the mail servers' }: {
  results: MailProtocolResult[];
  busy: boolean;
  waiting?: string;
}) {
  return (
    <div aria-live="polite" data-testid="mail-test-results">
      {busy && (
        <p className="flex min-h-11 items-center gap-2 text-sm text-slate-300">
          <Loader2 size={16} className="shrink-0 animate-spin motion-reduce:animate-none" aria-hidden /> {waiting}
        </p>
      )}
      {!busy && results.length > 0 && (
        <ul className="space-y-2">
          {results.map((result) => {
            const last = result.steps[result.steps.length - 1];
            const Icon = result.ok ? CheckCircle2 : XCircle;
            return (
              <li
                key={result.protocol}
                data-testid={`mail-result-${result.protocol}`}
                className={`flex items-start gap-3 rounded-xl border p-3 ${result.ok ? 'border-emerald-400/20 bg-emerald-500/5' : 'border-rose-400/30 bg-rose-500/5'}`}
              >
                <Icon size={18} className={`mt-0.5 shrink-0 ${result.ok ? 'text-emerald-300' : 'text-rose-300'}`} aria-hidden />
                <div className="min-w-0 flex-1 text-sm">
                  <p className="font-medium text-white">
                    {result.name}: {result.ok ? 'works' : 'does not work'}
                  </p>
                  {last && <p className="mt-0.5 break-words text-slate-300">{last.message}</p>}
                  {last?.hint && <p className="mt-1 break-words text-slate-200">{last.hint}</p>}
                  {result.steps.length > 1 && (
                    <details className="mt-1">
                      <summary className="flex min-h-11 cursor-pointer items-center text-xs text-slate-300 underline underline-offset-2">Show every step</summary>
                      <ol className="space-y-1 pb-1 text-xs text-slate-300">
                        {result.steps.map((step, index) => (
                          <li key={`${step.step}-${index}`} className="break-words">
                            {step.ok ? 'OK' : 'Failed'}: {step.message}
                          </li>
                        ))}
                      </ol>
                    </details>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
