import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CalendarDays, ChevronLeft, ChevronRight, Droplets, Loader2, Lock, Plus, Save, Share2, Trash2, X } from 'lucide-react';
import { Link, useNavigate } from 'react-router-dom';
import toast from 'react-hot-toast';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import { errorText } from '../../lib/errorText';
import { formatDayLabel, localDay } from '../../lib/healthHub';
import type { CycleFlow, HealthCycleGuidance, HealthCycleLog, HealthCycleState } from '../../types/api';
import DetailPage from './DetailPage';
import EventTimeline from './EventTimeline';
import HealthRangeChart from './HealthRangeChart';
import type { DetailBucket } from '../../lib/healthDetailRanges';

const FLOW_OPTIONS: Array<[CycleFlow, string]> = [
  ['spotting', 'Spotting'],
  ['light', 'Light'],
  ['medium', 'Medium'],
  ['heavy', 'Heavy'],
];

const SYMPTOM_OPTIONS: Array<[string, string]> = [
  ['cramps', 'Cramps'],
  ['headache', 'Headache'],
  ['bloating', 'Bloating'],
  ['acne', 'Acne'],
  ['breast_tenderness', 'Breast tenderness'],
  ['fatigue', 'Fatigue'],
  ['cravings', 'Cravings'],
  ['backache', 'Backache'],
  ['nausea', 'Nausea'],
  ['insomnia', 'Poor sleep'],
  ['mood_swing', 'Mood changes'],
];

function toIsoDay(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function monthLabel(year: number, month: number): string {
  return new Date(year, month, 1).toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
}

function buildMonthDays(year: number, month: number): Array<string | null> {
  const first = new Date(year, month, 1);
  const startDow = first.getDay();
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const cells: Array<string | null> = [];
  for (let i = 0; i < startDow; i += 1) cells.push(null);
  for (let d = 1; d <= daysInMonth; d += 1) cells.push(toIsoDay(new Date(year, month, d)));
  while (cells.length % 7 !== 0) cells.push(null);
  return cells;
}

function isBetween(day: string, start: string, end: string): boolean {
  return day >= start && day <= end;
}

function computePredictedDays(summary: HealthCycleState['summary'], periods: HealthCycleState['periods']): Set<string> {
  const out = new Set<string>();
  if (!summary?.next_period_start) return out;
  const periodLen = summary.period_length_used ?? 5;
  const start = new Date(`${summary.next_period_start}T12:00:00`);
  if (Number.isNaN(start.getTime())) return out;
  for (let i = 0; i < periodLen; i += 1) {
    const d = new Date(start);
    d.setDate(start.getDate() + i);
    out.add(toIsoDay(d));
  }
  // also mark future days in current logged open period if any? no, keep simple
  void periods;
  return out;
}

function loggedPeriodDays(periods: HealthCycleState['periods']): Set<string> {
  const out = new Set<string>();
  for (const p of periods) {
    const start = p.start_day;
    const end = p.end_day ?? p.start_day;
    const s = new Date(`${start}T12:00:00`);
    const e = new Date(`${end}T12:00:00`);
    if (Number.isNaN(s.getTime()) || Number.isNaN(e.getTime())) continue;
    for (let d = new Date(s); d <= e; d.setDate(d.getDate() + 1)) {
      out.add(toIsoDay(d));
    }
  }
  return out;
}

function confidenceLabel(confidence: string | undefined): string {
  if (confidence === 'high') return 'High confidence';
  if (confidence === 'medium') return 'Medium confidence';
  return 'Low confidence';
}

function GuidanceSection({ guidance, ageBand }: { guidance: HealthCycleGuidance | null | undefined; ageBand?: string | null }) {
  if (!guidance) return null;
  return (
    <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-guidance">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Health advice - {guidance.title}</h2>
          <p className="mt-0.5 text-[10px] text-slate-500">{guidance.disclaimer}</p>
        </div>
        <span className="rounded-full border border-white/10 bg-white/[0.03] px-2 py-0.5 text-[10px] text-slate-400">
          {guidance.teen ? 'Teen-friendly' : 'Adult'} guidance
        </span>
      </div>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        {guidance.sections.map((section) => (
          <div key={section.key} className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
            <h3 className="text-xs font-semibold text-slate-200">{section.label}</h3>
            <ul className="mt-2 space-y-2">
              {section.items.map((item, idx) => (
                <li key={idx} className="text-[11px] text-slate-400">
                  <p>{item.text}</p>
                  <div className="mt-1 flex flex-wrap items-center gap-2">
                    <span className={`rounded-full px-2 py-0.5 text-[9px] font-semibold uppercase tracking-wider ${item.confidence === 'well_supported' ? 'bg-emerald-500/15 text-emerald-300' : 'bg-amber-500/15 text-amber-300'}`}>
                      {item.confidence === 'well_supported' ? 'Well supported' : 'May help'}
                    </span>
                    {item.links?.map((link) => (
                      <Link key={link.href} to={link.href} className="text-[10px] font-semibold text-purple-300 hover:text-purple-200">
                        {link.label}
                      </Link>
                    ))}
                  </div>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      {ageBand === 'teen_11_15' && (
        <p className="mt-3 text-[10px] text-slate-500">Teen mode: fertility and ovulation features are off for this age group.</p>
      )}
    </section>
  );
}

function LogEditor({
  day,
  existing,
  onSaved,
  canUseOvulationTest,
}: {
  day: string;
  existing: HealthCycleLog | undefined;
  onSaved: () => void;
  canUseOvulationTest: boolean;
}) {
  const [symptoms, setSymptoms] = useState<string[]>(existing?.symptoms ?? []);
  const [mood, setMood] = useState(existing?.mood ? String(existing.mood) : '');
  const [energy, setEnergy] = useState(existing?.energy ? String(existing.energy) : '');
  const [bbt, setBbt] = useState(existing?.bbt_c ? String(existing.bbt_c) : '');
  const [ovulation, setOvulation] = useState(existing?.ovulation_test ?? '');
  const [note, setNote] = useState(existing?.note ?? '');

  const save = useMutation({
    mutationFn: () =>
      api.saveHealthCycleLog(day, {
        symptoms,
        mood: mood ? Number(mood) : null,
        energy: energy ? Number(energy) : null,
        bbt_c: bbt ? Number(bbt) : null,
        ovulation_test: canUseOvulationTest && ovulation
          ? (ovulation as 'negative' | 'positive' | 'inconclusive')
          : null,
        note: note.trim(),
      }),
    onSuccess: () => { toast.success(`Saved ${formatDayLabel(day)}`); onSaved(); },
    onError: (error: Error) => toast.error(error.message || 'Could not save the log'),
  });

  const remove = useMutation({
    mutationFn: () => api.deleteHealthCycleLog(day),
    onSuccess: () => { toast.success('Log removed'); onSaved(); },
    onError: (error: Error) => toast.error(error.message || 'Could not remove the log'),
  });

  return (
    <div className="mt-3 space-y-3" data-testid="cycle-quick-log">
      <div>
        <p className="text-[10px] uppercase tracking-wider text-slate-500">How does today feel?</p>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {SYMPTOM_OPTIONS.map(([value, label]) => {
            const active = symptoms.includes(value);
            return (
              <button
                key={value}
                type="button"
                aria-pressed={active}
                onClick={() => setSymptoms((cur) => active ? cur.filter((s) => s !== value) : [...cur, value])}
                className={`rounded-full border px-2.5 py-1 text-[10px] font-medium transition-colors pointer-coarse:py-1.5 ${active ? 'border-purple-500/40 bg-purple-500/20 text-purple-200' : 'border-white/10 bg-white/[0.03] text-slate-400 hover:text-white'}`}
              >
                {label}
              </button>
            );
          })}
        </div>
      </div>
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <label className="text-[10px] text-slate-500">Mood
          <select value={mood} onChange={(e) => setMood(e.target.value)} className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10">
            <option value="">-</option>
            {[1,2,3,4,5].map((v) => <option key={v} value={v}>{v}</option>)}
          </select>
        </label>
        <label className="text-[10px] text-slate-500">Energy
          <select value={energy} onChange={(e) => setEnergy(e.target.value)} className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10">
            <option value="">-</option>
            {[1,2,3,4,5].map((v) => <option key={v} value={v}>{v}</option>)}
          </select>
        </label>
        <label className="text-[10px] text-slate-500">Temp C
          <input type="number" step="0.01" inputMode="decimal" value={bbt} onChange={(e) => setBbt(e.target.value)} placeholder="optional" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
        </label>
        {canUseOvulationTest && (
          <label className="text-[10px] text-slate-500">Ovulation test
            <select value={ovulation} onChange={(e) => setOvulation(e.target.value)} className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10">
              <option value="">-</option>
              <option value="negative">Negative</option>
              <option value="positive">Positive</option>
              <option value="inconclusive">Inconclusive</option>
            </select>
          </label>
        )}
      </div>
      <label className="block text-[10px] text-slate-500">Note
        <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} placeholder="Anything worth remembering" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
      </label>
      <div className="flex items-center gap-2">
        <button type="button" onClick={() => save.mutate()} disabled={save.isPending} className="glass-button inline-flex min-h-9 items-center gap-1.5 px-3 text-xs font-semibold disabled:opacity-50 pointer-coarse:min-h-10">
          {save.isPending ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />} Save day
        </button>
        {existing && (
          <button type="button" onClick={() => remove.mutate()} disabled={remove.isPending} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2 text-xs text-slate-500 hover:text-red-300 disabled:opacity-50">
            <Trash2 size={13} /> Remove
          </button>
        )}
      </div>
    </div>
  );
}

export default function CycleDetail() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const today = useMemo(() => localDay(), []);
  const [monthDate, setMonthDate] = useState(() => {
    const d = new Date(`${today}T12:00:00`);
    return new Date(d.getFullYear(), d.getMonth(), 1);
  });
  const [selectedDay, setSelectedDay] = useState(today);
  const [startDay, setStartDay] = useState(today);
  const [endDay, setEndDay] = useState('');
  const [flow, setFlow] = useState<CycleFlow>('medium');
  const [periodNote, setPeriodNote] = useState('');
  const [avgCycle, setAvgCycle] = useState('');
  const [avgPeriod, setAvgPeriod] = useState('');
  const [guardian, setGuardian] = useState('');
  const [shareViewer, setShareViewer] = useState('');
  const [showSettings, setShowSettings] = useState(false);

  const cycleQuery = useQuery({
    queryKey: ['health-cycle', today],
    queryFn: () => api.getHealthCycle(today),
    staleTime: 60_000,
  });
  const familyQuery = useQuery({
    queryKey: ['family-directory'],
    queryFn: () => api.getFamilyDirectory(),
    staleTime: 300_000,
  });
  const sharesQuery = useQuery({
    queryKey: ['health-shares'],
    queryFn: () => api.getHealthShares(),
  });
  const belovedSupportStatus = useQuery({
    queryKey: ['beloved-cycle-support-status'],
    queryFn: () => api.getBelovedCycleSupportStatus(),
    staleTime: 60_000,
    retry: false,
  });
  const belovedSupportMutation = useMutation({
    mutationFn: (optedIn: boolean) => api.setBelovedCycleSupportStatus(optedIn),
    onSuccess: () => { toast.success('Beloved support updated'); void queryClient.invalidateQueries({ queryKey: ['beloved-cycle-support-status'] }); },
    onError: (error: Error) => toast.error(error.message || 'Could not update Beloved support'),
  });

  const data = cycleQuery.data ?? null;
  const applicable = data?.applicable ?? false;
  const enabled = data?.enabled ?? false;
  const summary = data?.summary ?? null;
  const periods = data?.periods ?? [];
  const logs = data?.logs ?? [];
  const currentLog = logs.find((entry) => entry.day === selectedDay);
  const cycleShares = (sharesQuery.data?.shares ?? []).filter((share) => share.scope === 'cycle');

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['health-cycle'] });
    void queryClient.invalidateQueries({ queryKey: ['health-shares'] });
    void queryClient.invalidateQueries({ queryKey: ['health-summary'] });
    void queryClient.invalidateQueries({ queryKey: ['health-family'] });
  };

  const settingsMutation = useMutation({
    mutationFn: (body: Parameters<typeof api.updateHealthCycleSettings>[0]) => api.updateHealthCycleSettings(body),
    onSuccess: () => { toast.success('Cycle settings saved'); invalidate(); },
    onError: (error: Error) => toast.error(error.message || 'Could not save cycle settings'),
  });
  const addPeriod = useMutation({
    mutationFn: () => api.addHealthCyclePeriod({ start_day: startDay, end_day: endDay || null, flow, note: periodNote.trim() }),
    onSuccess: () => { toast.success('Period logged'); setEndDay(''); setPeriodNote(''); invalidate(); },
    onError: (error: Error) => toast.error(error.message || 'Could not log the period'),
  });
  const removePeriod = useMutation({
    mutationFn: (periodId: number) => api.deleteHealthCyclePeriod(periodId),
    onSuccess: () => { toast.success('Period removed'); invalidate(); },
    onError: (error: Error) => toast.error(error.message || 'Could not remove the period'),
  });
  const shareMutation = useMutation({
    mutationFn: (body: { viewer: string; enabled: boolean }) => api.updateHealthShare({ viewer: body.viewer, scope: 'cycle', enabled: body.enabled }),
    onSuccess: () => { toast.success('Cycle sharing updated'); invalidate(); },
    onError: (error: Error) => toast.error(error.message || 'Could not update sharing'),
  });

  const loggedDays = useMemo(() => loggedPeriodDays(periods), [periods]);
  const predictedDays = useMemo(() => computePredictedDays(summary, periods), [summary, periods]);
  const monthCells = useMemo(() => buildMonthDays(monthDate.getFullYear(), monthDate.getMonth()), [monthDate]);

  const cycleBuckets: DetailBucket[] = [];
  for (let i = 0; i < periods.length - 1; i += 1) {
    const later = new Date(`${periods[i].start_day}T12:00:00`);
    const earlier = new Date(`${periods[i + 1].start_day}T12:00:00`);
    const length = Math.round((later.getTime() - earlier.getTime()) / 86_400_000);
    if (Number.isFinite(length) && length > 0 && length <= 90) {
      cycleBuckets.push({ key: periods[i].start_day, label: periods[i].start_day.slice(5), value: length });
    }
  }
  const recentCycles = cycleBuckets.slice(0, 6).reverse();

  if (cycleQuery.isLoading) {
    return (
      <DetailPage title="Cycle" subtitle="Cycle tracking" onBack={() => navigate(-1)} testId="cycle-detail">
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5 text-slate-400">
          <Loader2 size={14} className="inline animate-spin mr-2" /> Loading cycle...
        </section>
      </DetailPage>
    );
  }

  if (cycleQuery.isError && !data) {
    return (
      <DetailPage title="Cycle" subtitle="Cycle tracking" onBack={() => navigate(-1)} testId="cycle-detail">
        <section className="glass-panel rounded-2xl border border-amber-500/30 p-4 sm:p-5" data-testid="cycle-detail-error">
          <p className="text-sm text-amber-200">{errorText(cycleQuery.error, 'Could not load cycle data')}</p>
          <button type="button" onClick={() => void cycleQuery.refetch()} className="glass-button mt-3 inline-flex min-h-10 items-center px-3 text-xs font-semibold">Try again</button>
        </section>
      </DetailPage>
    );
  }

  if (!applicable) {
    // Hidden when not applicable - render nothing meaningful; route should not be discoverable.
    return (
      <DetailPage title="Cycle" subtitle="Cycle tracking" onBack={() => navigate(-1)} testId="cycle-detail">
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5 text-center" data-testid="cycle-detail-not-applicable">
          <p className="text-sm text-slate-300">Cycle tracking is not available for this profile.</p>
        </section>
      </DetailPage>
    );
  }

  if (!enabled) {
    return (
      <DetailPage title="Cycle" subtitle="Private cycle tracking" onBack={() => navigate(-1)} testId="cycle-detail">
        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-detail-not-enabled">
          <p className="flex items-center gap-1 text-[11px] text-slate-500"><Lock size={11} /> Private: only you, plus anyone you explicitly share with.</p>
          <h2 className="mt-2 text-lg font-semibold text-white">Turn on cycle tracking</h2>
          <p className="mt-2 text-sm text-slate-400">Log period dates and symptoms to see an estimated phase and next period. This is a calendar estimate, not a diagnosis, and not contraception.</p>
          <button type="button" onClick={() => settingsMutation.mutate({ enabled: true })} disabled={settingsMutation.isPending} className="glass-button mt-4 inline-flex min-h-10 items-center gap-1.5 px-3 text-xs font-semibold disabled:opacity-50">
            {settingsMutation.isPending ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />} Turn on cycle tracking
          </button>
        </section>
      </DetailPage>
    );
  }

  const nextLabel = summary?.days_until_next_period == null
    ? null
    : summary.days_until_next_period > 1 ? `in ${summary.days_until_next_period} days`
    : summary.days_until_next_period === 1 ? 'tomorrow'
    : summary.days_until_next_period === 0 ? 'today'
    : `about ${Math.abs(summary.days_until_next_period)} days late`;

  const canUseOvulationTest = !data?.is_minor && Boolean(data?.show_fertile_window);

  return (
    <DetailPage
      title="Cycle"
      subtitle="Private cycle tracking"
      onBack={() => navigate(-1)}
      testId="cycle-detail"
      aside={<EventTimeline userId={user?.username ?? undefined} days={30} />}
    >
      <div className="space-y-4 sm:space-y-5">
        <p className="flex items-center gap-1 text-[11px] text-slate-500" data-testid="cycle-privacy-banner">
          <Lock size={11} /> Private: only you, plus anyone you explicitly share with.
        </p>

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-today-summary">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Today</p>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <p className="text-3xl sm:text-4xl font-bold text-white">{summary?.phase_label ?? 'Getting to know your cycle'}</p>
                {summary?.cycle_day != null && <p className="text-sm text-slate-400">Cycle day {summary.cycle_day}</p>}
              </div>
              {nextLabel && <p className="mt-1 text-sm text-slate-300">Next period {nextLabel}{summary?.next_period_start ? ` (${formatDayLabel(summary.next_period_start)})` : ''}</p>}
              <p className="mt-2 text-[11px] text-slate-400">{summary?.detail}</p>
              {summary?.irregular && <p className="mt-1 text-[10px] text-amber-300/90">Your logged cycles vary widely; treat dates as a loose estimate.</p>}
              <p className="mt-2 text-[10px] text-slate-500">{summary?.disclaimer ?? 'Estimates only, based on logged dates.'} Not a diagnosis, not contraception.</p>
            </div>
            <div className="flex flex-col items-end gap-2">
              <span className="rounded-full border border-white/10 bg-white/[0.03] px-2 py-0.5 text-[10px] text-slate-400">{confidenceLabel(summary?.confidence)}</span>
              <button type="button" onClick={() => setShowSettings((v) => !v)} className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold pointer-coarse:min-h-10">Settings</button>
            </div>
          </div>
        </section>

        <GuidanceSection guidance={data?.guidance} ageBand={data?.age_band} />

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-calendar">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Calendar</h2>
            <div className="flex items-center gap-1">
              <button type="button" aria-label="Previous month" onClick={() => setMonthDate(new Date(monthDate.getFullYear(), monthDate.getMonth() - 1, 1))} className="rounded-lg p-2 text-slate-400 hover:text-white"><ChevronLeft size={14} /></button>
              <p className="min-w-[9rem] text-center text-xs font-semibold text-slate-200">{monthLabel(monthDate.getFullYear(), monthDate.getMonth())}</p>
              <button type="button" aria-label="Next month" onClick={() => setMonthDate(new Date(monthDate.getFullYear(), monthDate.getMonth() + 1, 1))} className="rounded-lg p-2 text-slate-400 hover:text-white"><ChevronRight size={14} /></button>
            </div>
          </div>
          <div className="mt-3 grid grid-cols-7 gap-1 text-center text-[10px] text-slate-500">
            {['S','M','T','W','T','F','S'].map((d, i) => <div key={`${d}-${i}`} className="py-1">{d}</div>)}
          </div>
          <div className="grid grid-cols-7 gap-1">
            {monthCells.map((day, idx) => {
              if (!day) return <div key={`e-${idx}`} className="h-9 sm:h-10" />;
              const isToday = day === today;
              const logged = loggedDays.has(day);
              const predicted = !logged && predictedDays.has(day);
              const selected = day === selectedDay;
              return (
                <button
                  key={day}
                  type="button"
                  onClick={() => { setSelectedDay(day); setStartDay(day); }}
                  className={`h-9 sm:h-10 rounded-lg text-xs font-medium transition-colors ${selected ? 'ring-1 ring-purple-400/60' : ''} ${logged ? 'bg-rose-500/25 text-rose-100' : predicted ? 'border border-dashed border-rose-400/40 text-rose-200' : 'text-slate-300 hover:bg-white/[0.04]'} ${isToday ? 'font-bold underline decoration-purple-400/70 underline-offset-2' : ''}`}
                  aria-label={`${day}${logged ? ' logged period' : ''}${predicted ? ' predicted period' : ''}${isToday ? ' today' : ''}`}
                  data-testid={`cycle-day-${day}`}
                >
                  {Number(day.slice(8))}
                </button>
              );
            })}
          </div>
          <div className="mt-3 flex flex-wrap gap-3 text-[10px] text-slate-500">
            <span className="inline-flex items-center gap-1"><span className="h-2.5 w-2.5 rounded bg-rose-500/40" /> Logged period</span>
            <span className="inline-flex items-center gap-1"><span className="h-2.5 w-2.5 rounded border border-dashed border-rose-400/50" /> Predicted</span>
            <span className="inline-flex items-center gap-1"><span className="h-2.5 w-2.5 rounded bg-purple-400/40" /> Today</span>
          </div>
        </section>

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-log-panel">
          <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Quick log</h2>
          <div className="mt-3 grid gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <h3 className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-300"><CalendarDays size={13} className="text-rose-300" /> Log a period</h3>
              <div className="mt-2 grid grid-cols-2 gap-2">
                <label className="text-[10px] text-slate-500">Start
                  <input type="date" value={startDay} max={today} onChange={(e) => setStartDay(e.target.value)} className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
                </label>
                <label className="text-[10px] text-slate-500">End (optional)
                  <input type="date" value={endDay} min={startDay} max={today} onChange={(e) => setEndDay(e.target.value)} className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
                </label>
              </div>
              <div className="mt-2 flex items-end gap-2">
                <label className="flex-1 text-[10px] text-slate-500">Flow
                  <select value={flow} onChange={(e) => setFlow(e.target.value as CycleFlow)} className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10">
                    {FLOW_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                  </select>
                </label>
                <button type="button" onClick={() => addPeriod.mutate()} disabled={addPeriod.isPending || !startDay} className="glass-button inline-flex min-h-9 items-center gap-1.5 px-3 text-xs font-semibold disabled:opacity-50 pointer-coarse:min-h-10">
                  {addPeriod.isPending ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />} Log
                </button>
              </div>
              <label className="mt-2 block text-[10px] text-slate-500">Note
                <input value={periodNote} onChange={(e) => setPeriodNote(e.target.value)} maxLength={200} placeholder="Note (optional)" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
              </label>
            </div>
            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-[11px] font-semibold text-slate-300">Daily symptoms</h3>
                <label className="text-[10px] text-slate-500">Day
                  <input type="date" value={selectedDay} max={today} onChange={(e) => setSelectedDay(e.target.value)} className="glass-input ml-2 h-8 px-2 text-[11px] pointer-coarse:h-9" />
                </label>
              </div>
              <LogEditor key={`${selectedDay}-${currentLog?.updated_at ?? 'new'}`} day={selectedDay} existing={currentLog} onSaved={invalidate} canUseOvulationTest={canUseOvulationTest} />
            </div>
          </div>
        </section>

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-predictions">
          <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Predictions and insights</h2>
          <div className="mt-3 grid gap-4 lg:grid-cols-2">
            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <p className="text-xs text-slate-400">Estimated phase</p>
              <p className="mt-1 text-lg font-semibold text-white">{summary?.phase_label ?? 'Not enough data'}</p>
              <p className="mt-1 text-[11px] text-slate-400">Next period: {summary?.next_period_start ? formatDayLabel(summary.next_period_start) : 'Not enough data yet'}{nextLabel ? ` (${nextLabel})` : ''}</p>
              <p className="mt-1 text-[11px] text-slate-400">Confidence: {confidenceLabel(summary?.confidence)}</p>
              {summary?.estimated_ovulation_day != null && data?.show_fertile_window && !data?.is_minor && (
                <p className="mt-1 text-[11px] text-slate-400">Estimated ovulation day: {summary.estimated_ovulation_day} (estimate, not contraception)</p>
              )}
              <p className="mt-2 text-[10px] text-slate-500">Estimates only, based on logged dates. Not a diagnosis, not contraception.</p>
            </div>
            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <p className="text-xs text-slate-400">History</p>
              <p className="mt-1 text-[11px] text-slate-300">Average cycle: {summary?.cycle_length_used != null ? `${summary.cycle_length_used} days` : 'Not enough data'}</p>
              <p className="text-[11px] text-slate-300">Average period: {summary?.period_length_used != null ? `${summary.period_length_used} days` : 'Not enough data'}</p>
              <p className="text-[11px] text-slate-300">Variation: {summary?.variation_days != null ? `${summary.variation_days} days` : 'Not enough data'}</p>
              {recentCycles.length >= 2 && (
                <div className="mt-3">
                  <HealthRangeChart buckets={recentCycles} goal={summary?.cycle_length_used ?? 0} formatValue={(v) => `${Math.round(v)} days`} label="cycle length" accent="purple" />
                </div>
              )}
            </div>
          </div>
          <div className="mt-4" data-testid="cycle-detail-periods">
            <h3 className="text-[11px] font-semibold text-slate-300">Period history</h3>
            {periods.length === 0 ? (
              <p className="mt-2 text-xs text-slate-500">No periods logged yet.</p>
            ) : (
              <ul className="mt-2 space-y-1">
                {periods.slice(0, 12).map((period) => (
                  <li key={period.id} className="flex items-center justify-between gap-2 rounded-lg border border-white/5 bg-white/[0.02] px-2 py-1.5 text-[11px] text-slate-300">
                    <span>{formatDayLabel(period.start_day)}{period.end_day ? ` - ${formatDayLabel(period.end_day)}` : ''}<span className="ml-1.5 capitalize text-slate-500">{period.flow}</span></span>
                    <button type="button" aria-label={`Remove period starting ${period.start_day}`} onClick={() => removePeriod.mutate(period.id)} disabled={removePeriod.isPending} className="text-slate-500 hover:text-red-300 disabled:opacity-50"><X size={12} /></button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-settings">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Reminders and settings</h2>
            <button type="button" onClick={() => setShowSettings((v) => !v)} className="text-xs text-slate-400 hover:text-white">{showSettings ? 'Hide' : 'Show'}</button>
          </div>
          <div className={`mt-3 space-y-4 ${showSettings ? '' : 'hidden sm:block'}`}>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="text-[10px] text-slate-500">Average cycle (days)
                <input type="number" min={15} max={90} value={avgCycle || (data.average_cycle_length ? String(data.average_cycle_length) : '')} onChange={(e) => setAvgCycle(e.target.value)} placeholder="learned" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
              </label>
              <label className="text-[10px] text-slate-500">Average period (days)
                <input type="number" min={1} max={20} value={avgPeriod || (data.average_period_length ? String(data.average_period_length) : '')} onChange={(e) => setAvgPeriod(e.target.value)} placeholder="learned" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
              </label>
            </div>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => settingsMutation.mutate({ average_cycle_length: avgCycle ? Number(avgCycle) : null, average_period_length: avgPeriod ? Number(avgPeriod) : null })} disabled={settingsMutation.isPending} className="glass-button inline-flex min-h-9 items-center gap-1.5 px-3 text-xs font-semibold disabled:opacity-50 pointer-coarse:min-h-10">
                {settingsMutation.isPending ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />} Save settings
              </button>
              <button type="button" onClick={() => settingsMutation.mutate({ enabled: false })} disabled={settingsMutation.isPending} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg px-3 text-xs text-slate-400 hover:text-red-300 disabled:opacity-50">Turn off tracking</button>
            </div>

            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <h3 className="text-[11px] font-semibold text-slate-300">Reminders</h3>
              <p className="mt-1 text-[10px] text-slate-500">Reminders are stored on this device.</p>
              <div className="mt-2 space-y-2">
                <label className="flex items-center gap-2 text-xs text-slate-300">
                  <input type="checkbox" checked={localStorage.getItem('cycle-remind-period') === '1'} onChange={(e) => { localStorage.setItem('cycle-remind-period', e.target.checked ? '1' : '0'); invalidate(); }} />
                  Period likely in 2 days
                </label>
                <label className="flex items-center gap-2 text-xs text-slate-300">
                  <input type="checkbox" checked={localStorage.getItem('cycle-remind-log') === '1'} onChange={(e) => { localStorage.setItem('cycle-remind-log', e.target.checked ? '1' : '0'); invalidate(); }} />
                  Log today
                </label>
              </div>
            </div>

            {!data.is_minor && (
              <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
                <h3 className="text-[11px] font-semibold text-slate-300">Fertile window (adults only)</h3>
                <p className="mt-1 text-[10px] text-slate-500">Off by default. Estimate, not contraception.</p>
                <label className="mt-2 flex items-center gap-2 text-xs text-slate-300">
                  <input type="checkbox" checked={Boolean(data.show_fertile_window)} onChange={(e) => settingsMutation.mutate({ show_fertile_window: e.target.checked })} />
                  Show fertile window estimate
                </label>
              </div>
            )}

            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <h3 className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-300"><Share2 size={13} /> Sharing</h3>
              <p className="mt-1 text-[10px] text-slate-500">Off by default. A shared person sees only the current phase and next-period estimate, never symptoms, flow, or notes.</p>
              {data.is_minor ? (
                <div className="mt-2 space-y-2">
                  <label className="block text-[10px] text-slate-500">Mother / trusted adult
                    <input value={guardian || data.guardian_username || ''} onChange={(e) => setGuardian(e.target.value)} placeholder="username" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
                  </label>
                  <button type="button" onClick={() => settingsMutation.mutate({ guardian_username: guardian.trim() || null })} disabled={settingsMutation.isPending} className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold disabled:opacity-50">Save guardian</button>
                  <p className="text-[10px] text-slate-500">Choose a mother or trusted adult above before sharing.</p>
                </div>
              ) : (
                <div className="mt-2 flex items-end gap-2">
                  <label className="flex-1 text-[10px] text-slate-500">Share with
                    <select value={shareViewer} onChange={(e) => setShareViewer(e.target.value)} className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10">
                      <option value="">Choose a person...</option>
                      {(familyQuery.data ?? []).filter((p) => p.username !== user?.username).map((p) => <option key={p.username} value={p.username}>{p.display_name || p.username}</option>)}
                    </select>
                  </label>
                  <button type="button" onClick={() => shareMutation.mutate({ viewer: shareViewer, enabled: true })} disabled={!shareViewer || shareMutation.isPending} className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold disabled:opacity-50">Share</button>
                </div>
              )}
              {cycleShares.length > 0 && (
                <ul className="mt-2 space-y-1">
                  {cycleShares.map((entry) => (
                    <li key={entry.viewer} className="flex items-center justify-between rounded-lg border border-white/5 bg-white/[0.02] px-2 py-1.5 text-[11px] text-slate-300">
                      <span>{entry.viewer}</span>
                      <button type="button" aria-label={`Stop sharing cycle data with ${entry.viewer}`} onClick={() => shareMutation.mutate({ viewer: entry.viewer, enabled: false })} className="text-slate-500 hover:text-red-300"><X size={12} /></button>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {belovedSupportStatus.data?.available && belovedSupportStatus.data?.role === 'mother' && !data.is_minor && (
              <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3" data-testid="cycle-beloved-support-optin">
                <h3 className="text-[11px] font-semibold text-slate-300">Beloved husband support</h3>
                <p className="mt-1 text-[10px] text-slate-500">Off by default. If you turn this on, your husband sees gentle phase words and support suggestions only. He never sees raw logs, symptoms, flow, temperature, or notes. You can pause or stop anytime.</p>
                <label className="mt-2 flex items-center gap-2 text-xs text-slate-300">
                  <input
                    type="checkbox"
                    checked={Boolean(belovedSupportStatus.data?.opted_in)}
                    onChange={(e) => belovedSupportMutation.mutate(e.target.checked)}
                    disabled={belovedSupportMutation.isPending}
                  />
                  Share gentle cycle support with my husband in Beloved
                </label>
              </div>
            )}

            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <h3 className="text-[11px] font-semibold text-slate-300">Data</h3>
              <div className="mt-2 flex flex-wrap gap-2">
                <a href="/api/health/export" className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold">Export data</a>
                <Link to="/fitness?tab=health" className="inline-flex min-h-9 items-center px-3 text-xs text-slate-400 hover:text-white">Health settings</Link>
              </div>
            </div>
          </div>
        </section>
      </div>
    </DetailPage>
  );
}
