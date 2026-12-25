import { useMemo, useRef, useState } from 'react';
import { Capacitor } from '@capacitor/core';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { FileText, Loader2, Printer, Save, Stethoscope } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import { clinicianDocument } from '../../lib/clinicianDocument';
import { errorText } from '../../lib/errorText';
import { saveBlob } from '../../lib/saveFile';
import Modal from '../ui/Modal';
import Toggle from '../ui/Toggle';

const PERIODS: Array<[number, string]> = [
  [30, 'Last month'],
  [90, 'Last 3 months'],
  [180, 'Last 6 months'],
  [365, 'Last year'],
];

const CONSENT_KEY = ['health-clinician-consent'];
const SUMMARY_KEY = 'health-clinician-summary';

/**
 * Health > Health: a page about yourself to print or save for the doctor.
 *
 * Nothing exists until the person switches it on, and nothing is sent to
 * anyone: the page is made here, and they decide who gets it.
 */
export default function ClinicianSummaryCard() {
  const queryClient = useQueryClient();
  const frame = useRef<HTMLIFrameElement | null>(null);
  const [days, setDays] = useState(90);
  const [open, setOpen] = useState(false);
  // The Android app's web view has no print command; a saved page prints from there.
  const canPrint = Capacitor.getPlatform() !== 'android';

  const consentQuery = useQuery({ queryKey: CONSENT_KEY, queryFn: () => api.getClinicianConsent() });
  const consent = consentQuery.data;

  const change = useMutation({
    mutationFn: (body: { consented: boolean; include_cycle: boolean }) => api.updateClinicianConsent(body),
    onSuccess: (saved) => {
      queryClient.setQueryData(CONSENT_KEY, saved);
      queryClient.removeQueries({ queryKey: [SUMMARY_KEY] });
    },
    onError: (error) => {
      toast.error(errorText(error, 'Could not change that'));
      void queryClient.invalidateQueries({ queryKey: CONSENT_KEY });
    },
  });

  const summaryQuery = useQuery({
    queryKey: [SUMMARY_KEY, days],
    queryFn: () => api.getClinicianExport(days),
    enabled: open && Boolean(consent?.consented),
  });
  const page = useMemo(() => (summaryQuery.data ? clinicianDocument(summaryQuery.data) : null), [summaryQuery.data]);

  const save = async () => {
    if (!page || !summaryQuery.data) return;
    try {
      const saved = await saveBlob(new Blob([page], { type: 'text/html' }), `health-summary-${summaryQuery.data.last_day}.html`);
      if (saved) toast.success('Summary saved');
    } catch (error) {
      toast.error(errorText(error, 'Could not save the summary'));
    }
  };

  const button = 'flex min-h-11 items-center justify-center gap-2 rounded-xl px-4 text-sm font-semibold transition-colors disabled:opacity-50';

  return (
    <section
      className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5"
      aria-labelledby="clinician-heading"
      data-testid="clinician-summary-card"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 id="clinician-heading" className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            <Stethoscope size={13} className="shrink-0 text-purple-300" aria-hidden />
            Clinician summary
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-slate-400">
            One page with your measurements, sleep, check-ins and food to take to the doctor. It is only for you to
            print or save; Jarvis sends it to nobody.
          </p>
        </div>
        <Toggle
          checked={Boolean(consent?.consented)}
          disabled={!consent || change.isPending}
          ariaLabel="Allow a clinician summary"
          testId="clinician-consent"
          onChange={(next) => change.mutate({ consented: next, include_cycle: false })}
        />
      </div>

      {consentQuery.isError && (
        <div className="mt-3 flex flex-wrap items-center gap-3 text-xs text-amber-300">
          Could not read this setting.
          <button type="button" className={`${button} bg-white/5 text-slate-200`} onClick={() => void consentQuery.refetch()}>
            Try again
          </button>
        </div>
      )}

      {consent?.consented && (
        <div className="mt-4 space-y-4">
          {consent.cycle_allowed && (
            <div className="flex items-center justify-between gap-3">
              <p className="min-w-0 text-sm text-slate-200">Include cycle dates and symptoms</p>
              <Toggle
                checked={consent.include_cycle}
                disabled={change.isPending}
                ariaLabel="Include cycle dates and symptoms"
                testId="clinician-cycle"
                onChange={(next) => change.mutate({ consented: true, include_cycle: next })}
              />
            </div>
          )}
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
            <label className="min-w-0 flex-1 text-xs text-slate-400">
              Period
              <select
                value={days}
                onChange={(event) => setDays(Number(event.target.value))}
                className="glass-input mt-1 h-11 w-full px-2 text-sm"
              >
                {PERIODS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </label>
            <button
              type="button"
              disabled={change.isPending}
              onClick={() => setOpen(true)}
              className={`${button} bg-purple-500/20 text-purple-200 hover:bg-purple-500/30`}
            >
              <FileText size={16} aria-hidden /> Open summary
            </button>
          </div>
        </div>
      )}

      <Modal isOpen={open} onClose={() => setOpen(false)} title="Summary for your doctor" size="4xl">
        {page ? (
          <div className="space-y-3">
            <iframe
              ref={frame}
              title="Summary for your doctor"
              // Same origin so it can be printed from here; no scripts can run in it.
              sandbox="allow-same-origin allow-modals"
              srcDoc={page}
              className="h-[55vh] w-full rounded-xl border border-white/10 bg-white"
              data-testid="clinician-page"
            />
            <div className="flex flex-col gap-2 sm:flex-row sm:justify-end">
              <button type="button" onClick={() => void save()} className={`${button} bg-white/5 text-slate-200 hover:bg-white/10`}>
                <Save size={16} aria-hidden /> Save as a file
              </button>
              {canPrint && (
                <button
                  type="button"
                  onClick={() => frame.current?.contentWindow?.print()}
                  className={`${button} bg-purple-500/20 text-purple-200 hover:bg-purple-500/30`}
                >
                  <Printer size={16} aria-hidden /> Print
                </button>
              )}
            </div>
            {!canPrint && <p className="text-xs text-slate-400">To print, save the file and open it in your browser.</p>}
          </div>
        ) : summaryQuery.isError ? (
          <div className="space-y-3 py-6 text-center text-sm text-slate-300">
            <p>{errorText(summaryQuery.error, 'Could not make the summary')}</p>
            <button type="button" className={`${button} mx-auto bg-white/5 text-slate-200`} onClick={() => void summaryQuery.refetch()}>
              Try again
            </button>
          </div>
        ) : (
          <p className="flex items-center justify-center gap-2 py-10 text-sm text-slate-300">
            <Loader2 size={16} className="animate-spin" aria-hidden /> Putting it together
          </p>
        )}
      </Modal>
    </section>
  );
}
