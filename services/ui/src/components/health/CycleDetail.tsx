import { useMemo, useState, type CSSProperties } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CalendarDays,
  CalendarPlus,
  ChevronLeft,
  ChevronRight,
  Droplets,
  HeartPulse,
  Loader2,
  Lock,
  Plus,
  Save,
  Share2,
  Trash2,
  X,
} from 'lucide-react';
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

/** Each phase points at a theme token, so the page follows every colour pack. */
const PHASE_COLOR: Record<string, string> = {
  menstrual: 'var(--ht-ring-2)',
  follicular: 'var(--ht-ring)',
  ovulation: 'var(--ht-ring-3)',
  luteal: 'var(--ht-accent-alt)',
  late: 'var(--ht-ring-2)',
  unknown: 'var(--site-accent)',
};

function toIsoDay(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function addDaysIso(iso: string, days: number): string {
  const d = new Date(`${iso}T12:00:00`);
  d.setDate(d.getDate() + days);
  return toIsoDay(d);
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

interface CycleForecast {
  predicted: Set<string>;
  fertile: Set<string>;
  ovulation: Set<string>;
  pms: Set<string>;
}

/**
 * Project the next year of estimated periods, fertile days and PMS from the
 * last logged period. The dedicated calendar scrolls months, so one cycle is
 * not enough: award-winning trackers always keep the next cycles visible.
 */
function computeForecast(
  summary: HealthCycleState['summary'],
  canShowFertile: boolean,
): CycleForecast {
  const out: CycleForecast = {
    predicted: new Set<string>(),
    fertile: new Set<string>(),
    ovulation: new Set<string>(),
    pms: new Set<string>(),
  };
  if (!summary?.next_period_start) return out;
  const periodLen = summary.period_length_used ?? 5;
  const cycleLen = summary.cycle_length_used ?? 28;
  const ovulationDay = summary.estimated_ovulation_day ?? Math.max(10, cycleLen - 14);
  const starts: string[] = [];
  if (summary.last_period_start) starts.push(summary.last_period_start);
  let projected = summary.next_period_start;
  for (let c = 0; c < 12; c += 1) {
    starts.push(projected);
    projected = addDaysIso(projected, cycleLen);
  }
  for (const start of starts) {
    const predicted = start >= summary.next_period_start;
    if (predicted) {
      for (let i = 0; i < periodLen; i += 1) out.predicted.add(addDaysIso(start, i));
      for (let i = 1; i <= 5; i += 1) out.pms.add(addDaysIso(start, -i));
    }
    if (canShowFertile) {
      const ov = addDaysIso(start, ovulationDay - 1);
      out.ovulation.add(ov);
      for (let i = -5; i <= 1; i += 1) out.fertile.add(addDaysIso(ov, i));
    }
  }
  return out;
}

function confidenceLabel(confidence: string | undefined): string {
  if (confidence === 'high') return 'High confidence';
  if (confidence === 'medium') return 'Medium confidence';
  return 'Low confidence';
}

function confidenceShort(confidence: string | undefined): string {
  if (confidence === 'high') return 'High';
  if (confidence === 'medium') return 'Medium';
  return 'Low';
}

function formatDuration(minutes: number | null | undefined): string {
  if (minutes == null) return '—';
  const hours = Math.floor(minutes / 60);
  const rest = Math.round(minutes % 60);
  return hours > 0 ? `${hours}h ${rest}m` : `${rest}m`;
}

function formatAverage(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return '—';
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

function StatTile({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
      <p className="text-[10px] uppercase tracking-wider text-slate-500">{label}</p>
      <p className="mt-1 text-xl font-bold text-white">{value}</p>
      {sub && <p className="mt-0.5 text-[10px] text-slate-500">{sub}</p>}
    </div>
  );
}

function LegendDot({ color, label, dashed = false }: { color: string; label: string; dashed?: boolean }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <span
        className={`h-2.5 w-2.5 rounded-full ${dashed ? 'border border-dashed bg-transparent' : ''}`}
        style={dashed ? { borderColor: color } : { background: color }}
      />
      {label}
    </span>
  );
}

function PhaseRing({ summary }: { summary: HealthCycleState['summary'] }) {
  const size = 132;
  const stroke = 11;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const length = summary?.cycle_length_used ?? 28;
  const day = summary?.cycle_day ?? 0;
  const progress = Math.max(0, Math.min(1, day / Math.max(length, 1)));
  const color = summary ? PHASE_COLOR[summary.phase] ?? 'var(--site-accent)' : 'var(--site-accent)';
  return (
    <div className="relative mx-auto h-32 w-32 shrink-0" data-testid="cycle-phase-ring">
      <svg viewBox={`0 0 ${size} ${size}`} className="h-full w-full -rotate-90" aria-hidden>
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke="var(--ht-progress-track)"
          strokeWidth={stroke}
          opacity={0.55}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={color}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - progress)}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <span className="text-[9px] font-semibold uppercase tracking-wider text-slate-500">Cycle day</span>
        <span className="text-2xl font-bold text-white">{summary?.cycle_day ?? '—'}</span>
        <span className="text-[9px] text-slate-500">of {length}</span>
      </div>
    </div>
  );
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
                      <Link key={link.href} to={link.href} className="inline-flex items-center text-[10px] font-semibold text-purple-300 hover:text-purple-200 pointer-coarse:min-h-11">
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
                className={`inline-flex items-center justify-center rounded-full border px-2.5 py-1 text-[10px] font-medium transition-colors pointer-coarse:min-h-11 pointer-coarse:py-1.5 ${active ? 'border-purple-500/40 bg-purple-500/20 text-purple-200' : 'border-white/10 bg-white/[0.03] text-slate-400 hover:text-white'}`}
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
        <button type="button" onClick={() => save.mutate()} disabled={save.isPending} className="glass-button inline-flex min-h-9 items-center gap-1.5 px-3 text-xs font-semibold disabled:opacity-50 pointer-coarse:min-h-11">
          {save.isPending ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />} Save day
        </button>
        {existing && (
          <button type="button" onClick={() => remove.mutate()} disabled={remove.isPending} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2 text-xs text-slate-500 hover:text-red-300 disabled:opacity-50 pointer-coarse:min-h-11">
            <Trash2 size={13} /> Remove
          </button>
        )}
      </div>
    </div>
  );
}

function PartnerSupportPreview({ token }: { token: string }) {
  const supportQuery = useQuery({
    queryKey: ['beloved-cycle-support', token],
    queryFn: () => api.getBelovedCycleSupport(token),
    staleTime: 60_000,
    retry: false,
  });
  const support = supportQuery.data;
  return (
    <section className="glass-panel rounded-2xl border border-white/5 p-4" data-testid="cycle-beloved-preview">
      <h2 className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
        <HeartPulse size={13} className="text-rose-300" /> For your husband
      </h2>
      <p className="mt-1.5 text-[10px] text-slate-500">
        Beloved shares gentle phase words and support ideas. He never sees your logs, symptoms, flow or notes.
      </p>
      {supportQuery.isLoading ? (
        <p className="mt-2 text-xs text-slate-500">Loading preview...</p>
      ) : support ? (
        <div className="mt-2 space-y-2">
          <p className="text-sm font-semibold text-white">{support.title ?? support.phase_label ?? 'Cycle support'}</p>
          {support.tips?.length ? (
            <ul className="space-y-1">
              {support.tips.slice(0, 3).map((tip, index) => (
                <li key={index} className="flex gap-1.5 text-[11px] text-slate-400">
                  <span className="mt-1 h-1 w-1 shrink-0 rounded-full" style={{ background: 'var(--ht-ring)' }} />
                  {tip}
                </li>
              ))}
            </ul>
          ) : null}
          {support.gentle_reminder && <p className="text-[10px] text-slate-500">{support.gentle_reminder}</p>}
          {support.disclaimer && <p className="text-[10px] text-slate-500">{support.disclaimer}</p>}
        </div>
      ) : (
        <p className="mt-2 text-xs text-slate-500">Preview unavailable right now.</p>
      )}
    </section>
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
  const data = cycleQuery.data ?? null;
  const enabled = data?.enabled ?? false;

  // The cycle page sits beside the rest of Health, so sleep, readiness, mood
  // and energy are read here too instead of asking people to cross-check tabs.
  const healthSummaryQuery = useQuery({
    queryKey: ['health-summary', today],
    queryFn: () => api.getHealthSummary(today),
    staleTime: 60_000,
    enabled,
  });
  const healthWeeklyQuery = useQuery({
    queryKey: ['health-weekly', today],
    queryFn: () => api.getHealthWeekly(today),
    staleTime: 120_000,
    enabled,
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

  const summary = data?.summary ?? null;
  const periods = useMemo(() => data?.periods ?? [], [data?.periods]);
  const logs = useMemo(() => data?.logs ?? [], [data?.logs]);
  const currentLog = logs.find((entry) => entry.day === selectedDay);
  const cycleShares = (sharesQuery.data?.shares ?? []).filter((share) => share.scope === 'cycle');
  const canShowFertile = !data?.is_minor && Boolean(data?.show_fertile_window);
  const canUseOvulationTest = canShowFertile;

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['health-cycle'] });
    void queryClient.invalidateQueries({ queryKey: ['health-shares'] });
    void queryClient.invalidateQueries({ queryKey: ['health-summary'] });
    void queryClient.invalidateQueries({ queryKey: ['health-weekly'] });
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
  const addToCalendar = useMutation({
    mutationFn: async () => {
      if (!summary?.next_period_start) throw new Error('No next period estimate yet');
      return api.addCalendarEvent({
        summary: 'Period expected',
        start_time: `${summary.next_period_start} 9:00`,
      });
    },
    onSuccess: (result) => {
      if (result.status === 'SUCCESS') toast.success('Added the next period to your calendar');
      else toast.error(result.message || 'The calendar service refused that.');
    },
    onError: (error: Error) => toast.error(error.message || 'Could not add the period to the calendar'),
  });

  const loggedDays = useMemo(() => loggedPeriodDays(periods), [periods]);
  const forecast = useMemo(() => computeForecast(summary, canShowFertile), [summary, canShowFertile]);
  const logDays = useMemo(() => new Set(logs.map((entry) => entry.day)), [logs]);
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

  const symptomStats = useMemo(() => {
    const counts = new Map<string, number>();
    for (const log of logs) {
      for (const symptom of log.symptoms ?? []) {
        counts.set(symptom, (counts.get(symptom) ?? 0) + 1);
      }
    }
    const top = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 4);
    const moods = logs.map((log) => log.mood).filter((value): value is number => typeof value === 'number');
    const energies = logs.map((log) => log.energy).filter((value): value is number => typeof value === 'number');
    return {
      top,
      loggedDays: logs.length,
      moodAvg: moods.length ? moods.reduce((a, b) => a + b, 0) / moods.length : null,
      energyAvg: energies.length ? energies.reduce((a, b) => a + b, 0) / energies.length : null,
    };
  }, [logs]);

  const healthSummary = healthSummaryQuery.data;
  const weekly = healthWeeklyQuery.data;
  const sleepScore = healthSummary?.sleep?.score;
  const sleepMinutes = healthSummary?.sleep?.last_night?.duration_minutes;
  const readiness = healthSummary?.readiness;
  const weeklyAverages = weekly?.averages ?? {};
  const belovedStatus = belovedSupportStatus.data;
  const partnerPreview = belovedStatus?.available && belovedStatus.opted_in && belovedStatus.token
    ? <PartnerSupportPreview token={belovedStatus.token} />
    : null;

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

  if (!data?.applicable) {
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

  const openSettings = () => {
    setShowSettings(true);
    window.requestAnimationFrame(() => {
      document.getElementById('cycle-settings')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  };

  const openQuickLog = () => {
    setSelectedDay(today);
    window.requestAnimationFrame(() => {
      document.getElementById('cycle-log-panel')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
  };

  return (
    <DetailPage
      title="Cycle"
      subtitle="Private cycle tracking"
      onBack={() => navigate(-1)}
      testId="cycle-detail"
      aside={
        <div className="space-y-4 sm:space-y-5">
          {partnerPreview}
          <EventTimeline userId={user?.username ?? undefined} days={30} />
        </div>
      }
    >
      <div className="space-y-4 sm:space-y-5">
        <p className="flex items-center gap-1 text-[11px] text-slate-500" data-testid="cycle-privacy-banner">
          <Lock size={11} /> Private: only you, plus anyone you explicitly share with.
        </p>

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-today-summary">
          <div className="flex flex-col gap-5 sm:flex-row sm:items-center">
            <PhaseRing summary={summary} />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <p className="flex items-center gap-1.5 text-[11px] text-slate-400 uppercase tracking-wider font-semibold">
                    <Droplets size={12} style={{ color: 'var(--ht-ring-2)' }} /> Today
                  </p>
                  <h2 className="mt-1 text-2xl font-bold text-white sm:text-3xl">{summary?.phase_label ?? 'Getting to know your cycle'}</h2>
                </div>
                <span className="rounded-full border border-white/10 bg-white/[0.03] px-2 py-0.5 text-[10px] text-slate-400">{confidenceLabel(summary?.confidence)}</span>
              </div>
              <div className="mt-2 flex flex-wrap gap-2">
                {summary?.next_period_start && (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-white/[0.03] px-2.5 py-1 text-[11px] text-slate-400">
                    <CalendarDays size={12} style={{ color: 'var(--ht-ring-2)' }} />
                    Next period {nextLabel ?? formatDayLabel(summary.next_period_start)}
                    {nextLabel ? ` · ${formatDayLabel(summary.next_period_start)}` : ''}
                  </span>
                )}
                {summary?.cycle_length_used != null && (
                  <span className="inline-flex items-center gap-1.5 rounded-full border border-white/10 bg-white/[0.03] px-2.5 py-1 text-[11px] text-slate-400">
                    Average {summary.cycle_length_used}-day cycle
                  </span>
                )}
              </div>
              <p className="mt-2 text-[11px] text-slate-400">{summary?.detail}</p>
              {summary?.irregular && <p className="mt-1 text-[10px] text-amber-300/90">Your logged cycles vary widely; treat dates as a loose estimate.</p>}
              <p className="mt-1.5 text-[10px] text-slate-500">{summary?.disclaimer ?? 'Estimates only, based on logged dates.'} Not a diagnosis, not contraception.</p>
              <div className="mt-3 flex flex-wrap gap-2">
                <button type="button" onClick={openQuickLog} className="glass-button inline-flex min-h-9 items-center gap-1.5 px-3 text-xs font-semibold pointer-coarse:min-h-11">
                  <CalendarDays size={13} /> Log today
                </button>
                <button
                  type="button"
                  onClick={() => addToCalendar.mutate()}
                  disabled={!summary?.next_period_start || addToCalendar.isPending}
                  className="glass-button inline-flex min-h-9 items-center gap-1.5 px-3 text-xs font-semibold disabled:opacity-50 pointer-coarse:min-h-11"
                >
                  {addToCalendar.isPending ? <Loader2 size={13} className="animate-spin" /> : <CalendarPlus size={13} />}
                  Add next period to calendar
                </button>
                <button type="button" onClick={openSettings} className="inline-flex min-h-9 items-center rounded-lg px-2.5 text-xs text-slate-400 hover:text-white pointer-coarse:min-h-11">
                  Settings
                </button>
              </div>
            </div>
          </div>
        </section>

        <GuidanceSection guidance={data?.guidance} ageBand={data?.age_band} />

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-calendar">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Calendar</h2>
              <p className="mt-0.5 text-[10px] text-slate-500">Period, fertile and PMS estimates at a glance.</p>
            </div>
            <div className="flex items-center gap-1">
              <button type="button" aria-label="Previous month" onClick={() => setMonthDate(new Date(monthDate.getFullYear(), monthDate.getMonth() - 1, 1))} className="flex h-11 w-11 items-center justify-center rounded-lg text-slate-400 hover:text-white"><ChevronLeft size={14} /></button>
              <p className="min-w-[9rem] text-center text-xs font-semibold text-slate-200">{monthLabel(monthDate.getFullYear(), monthDate.getMonth())}</p>
              <button type="button" aria-label="Next month" onClick={() => setMonthDate(new Date(monthDate.getFullYear(), monthDate.getMonth() + 1, 1))} className="flex h-11 w-11 items-center justify-center rounded-lg text-slate-400 hover:text-white"><ChevronRight size={14} /></button>
              <button type="button" onClick={() => { const d = new Date(`${today}T12:00:00`); setMonthDate(new Date(d.getFullYear(), d.getMonth(), 1)); setSelectedDay(today); }} className="ml-1 inline-flex min-h-11 items-center rounded-lg border border-white/10 px-3 text-[10px] font-semibold text-slate-400 hover:text-white">Today</button>
            </div>
          </div>
          <div className="mt-3 grid grid-cols-7 gap-1 text-center text-[10px] text-slate-500">
            {['S','M','T','W','T','F','S'].map((d, i) => <div key={`${d}-${i}`} className="py-1">{d}</div>)}
          </div>
          <div className="grid grid-cols-7 gap-1">
            {monthCells.map((day, idx) => {
              if (!day) return <div key={`e-${idx}`} className="h-10 sm:h-11" aria-hidden />;
              const isToday = day === today;
              const logged = loggedDays.has(day);
              const predicted = !logged && forecast.predicted.has(day);
              const fertile = forecast.fertile.has(day);
              const ovulation = forecast.ovulation.has(day);
              const pms = !logged && !predicted && forecast.pms.has(day);
              const hasLog = logDays.has(day);
              const selected = day === selectedDay;

              const cellStyle: CSSProperties = {};
              if (logged) {
                cellStyle.background = 'color-mix(in srgb, var(--ht-ring-2) 26%, transparent)';
                cellStyle.border = '1px solid color-mix(in srgb, var(--ht-ring-2) 55%, transparent)';
              } else if (predicted) {
                cellStyle.border = '1px dashed color-mix(in srgb, var(--ht-ring-2) 65%, transparent)';
              } else if (pms) {
                cellStyle.background = 'color-mix(in srgb, var(--ht-accent-alt) 9%, transparent)';
              } else if (fertile) {
                cellStyle.background = 'color-mix(in srgb, var(--ht-ring) 8%, transparent)';
              }
              if (isToday) cellStyle.boxShadow = 'inset 0 0 0 2px var(--ht-accent)';
              if (selected) {
                cellStyle.outline = '2px solid var(--ht-accent-alt)';
                cellStyle.outlineOffset = '-2px';
              }

              const notes = [
                logged ? 'logged period' : '',
                predicted ? 'predicted period' : '',
                fertile ? 'fertile window' : '',
                ovulation ? 'estimated ovulation' : '',
                pms ? 'PMS' : '',
                isToday ? 'today' : '',
              ].filter(Boolean).join(', ');

              return (
                <button
                  key={day}
                  type="button"
                  onClick={() => { setSelectedDay(day); setStartDay(day); }}
                  style={cellStyle}
                  className={`relative flex h-11 flex-col items-center justify-center rounded-xl text-xs font-medium text-slate-300 transition-colors hover:bg-white/[0.05] ${isToday ? 'font-bold' : ''}`}
                  aria-label={`${day}${notes ? ` — ${notes}` : ''}`}
                  data-testid={`cycle-day-${day}`}
                >
                  <span>{Number(day.slice(8))}</span>
                  <span className="mt-0.5 flex h-1.5 items-center gap-0.5">
                    {ovulation && <span className="h-1.5 w-1.5 rounded-full" style={{ background: 'var(--ht-ring-3)' }} title="Estimated ovulation" />}
                    {fertile && !ovulation && <span className="h-1.5 w-1.5 rounded-full" style={{ background: 'var(--ht-ring)' }} title="Fertile window" />}
                    {pms && <span className="h-1.5 w-1.5 rounded-full" style={{ background: 'var(--ht-accent-alt)' }} title="PMS window" />}
                    {hasLog && <span className="h-1.5 w-1.5 rounded-full" style={{ background: 'var(--ht-text-muted)' }} title="Symptoms logged" />}
                  </span>
                </button>
              );
            })}
          </div>
          <div className="mt-3 flex flex-wrap gap-x-3 gap-y-1.5 text-[10px] text-slate-500">
            <LegendDot color="var(--ht-ring-2)" label="Period" />
            <LegendDot color="var(--ht-ring-2)" label="Predicted" dashed />
            <LegendDot color="var(--ht-ring)" label="Fertile" />
            <LegendDot color="var(--ht-ring-3)" label="Ovulation" />
            <LegendDot color="var(--ht-accent-alt)" label="PMS" />
            <LegendDot color="var(--ht-text-muted)" label="Logged" />
          </div>
        </section>

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-log-panel">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <div>
              <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Quick log</h2>
              <p className="mt-0.5 text-[11px] text-slate-500">Logging {formatDayLabel(selectedDay)}</p>
            </div>
            <label className="text-[10px] text-slate-500">Jump to day
              <input type="date" value={selectedDay} max={today} onChange={(e) => { setSelectedDay(e.target.value); setStartDay(e.target.value); }} className="glass-input ml-2 h-9 px-2 text-xs pointer-coarse:h-11" />
            </label>
          </div>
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
                <button type="button" onClick={() => addPeriod.mutate()} disabled={addPeriod.isPending || !startDay} className="glass-button inline-flex min-h-9 items-center gap-1.5 px-3 text-xs font-semibold disabled:opacity-50 pointer-coarse:min-h-11">
                  {addPeriod.isPending ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />} Log
                </button>
              </div>
              <label className="mt-2 block text-[10px] text-slate-500">Note
                <input value={periodNote} onChange={(e) => setPeriodNote(e.target.value)} maxLength={200} placeholder="Note (optional)" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
              </label>
            </div>
            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <h3 className="text-[11px] font-semibold text-slate-300">Daily symptoms</h3>
              <p className="mt-1 text-[10px] text-slate-500">One color cue per signal, so a day is readable at a glance.</p>
              <LogEditor key={`${selectedDay}-${currentLog?.updated_at ?? 'new'}`} day={selectedDay} existing={currentLog} onSaved={invalidate} canUseOvulationTest={canUseOvulationTest} />
            </div>
          </div>
        </section>

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-predictions">
          <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Predictions and insights</h2>
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <StatTile label="Average cycle" value={summary?.cycle_length_used != null ? `${summary.cycle_length_used}` : '—'} sub="days" />
            <StatTile label="Average period" value={summary?.period_length_used != null ? `${summary.period_length_used}` : '—'} sub="days" />
            <StatTile label="Variation" value={summary?.variation_days != null ? `${summary.variation_days}` : '—'} sub="days between cycles" />
            <StatTile label="Confidence" value={confidenceShort(summary?.confidence)} sub="estimate quality" />
          </div>
          <div className="mt-3 rounded-xl border border-white/5 bg-white/[0.02] p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs text-slate-400">Cycle length history</p>
              <p className="text-[11px] text-slate-500">
                Next period: {summary?.next_period_start ? formatDayLabel(summary.next_period_start) : 'Not enough data yet'}
                {nextLabel ? ` (${nextLabel})` : ''}
              </p>
            </div>
            {recentCycles.length >= 2 ? (
              <div className="mt-3">
                <HealthRangeChart buckets={recentCycles} goal={summary?.cycle_length_used ?? 0} formatValue={(v) => `${Math.round(v)} days`} label="cycle length" accent="emerald" />
              </div>
            ) : (
              <p className="mt-2 text-xs text-slate-500">Log at least two periods to see your cycle-length trend.</p>
            )}
            {summary?.estimated_ovulation_day != null && canShowFertile && (
              <p className="mt-2 text-[11px] text-slate-400">Estimated ovulation day: {summary.estimated_ovulation_day} (estimate, not contraception)</p>
            )}
            <p className="mt-2 text-[10px] text-slate-500">Estimates only, based on logged dates. Not a diagnosis, not contraception.</p>
          </div>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <p className="text-xs text-slate-400">Symptoms you log most</p>
              {symptomStats.top.length > 0 ? (
                <div className="mt-2 space-y-2">
                  {symptomStats.top.map(([key, count]) => {
                    const label = SYMPTOM_OPTIONS.find(([value]) => value === key)?.[1] ?? key;
                    const max = symptomStats.top[0]?.[1] ?? 1;
                    return (
                      <div key={key}>
                        <div className="flex items-center justify-between text-[11px] text-slate-400">
                          <span>{label}</span>
                          <span>{count} day{count === 1 ? '' : 's'}</span>
                        </div>
                        <div className="mt-1 h-1.5 rounded-full" style={{ background: 'var(--ht-progress-track)' }}>
                          <div className="h-1.5 rounded-full" style={{ width: `${Math.round((count / max) * 100)}%`, background: 'var(--ht-progress)' }} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <p className="mt-2 text-xs text-slate-500">No symptoms logged yet. Tap any day above to add how you feel.</p>
              )}
            </div>
            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <p className="text-xs text-slate-400">How you have been feeling</p>
              <div className="mt-2 grid grid-cols-3 gap-2 text-center">
                <div>
                  <p className="text-lg font-semibold text-white">{formatAverage(symptomStats.moodAvg)}</p>
                  <p className="text-[10px] text-slate-500">Mood avg</p>
                </div>
                <div>
                  <p className="text-lg font-semibold text-white">{formatAverage(symptomStats.energyAvg)}</p>
                  <p className="text-[10px] text-slate-500">Energy avg</p>
                </div>
                <div>
                  <p className="text-lg font-semibold text-white">{symptomStats.loggedDays}</p>
                  <p className="text-[10px] text-slate-500">Days logged</p>
                </div>
              </div>
              <p className="mt-2 text-[10px] text-slate-500">Only you see these logs. Sharing shows phase words, never symptoms.</p>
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
                    <button type="button" aria-label={`Remove period starting ${period.start_day}`} onClick={() => removePeriod.mutate(period.id)} disabled={removePeriod.isPending} className="inline-flex items-center justify-center text-slate-500 hover:text-red-300 disabled:opacity-50 pointer-coarse:min-h-11 pointer-coarse:min-w-11"><X size={12} /></button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        <section className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-body-signals">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Body signals</h2>
              <p className="mt-0.5 text-[10px] text-slate-500">Your cycle beside sleep, readiness, mood and energy.</p>
            </div>
            <Link to="/fitness" className="inline-flex items-center text-[11px] font-semibold text-slate-400 hover:text-white pointer-coarse:min-h-11">Health hub</Link>
          </div>
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <StatTile label="Sleep" value={sleepScore?.score != null ? `${sleepScore.score}` : '—'} sub={sleepMinutes != null ? formatDuration(sleepMinutes) : 'No sleep logged yet'} />
            <StatTile label="Readiness" value={readiness?.score != null ? `${readiness.score}` : '—'} sub={readiness?.label ?? 'No readiness score yet'} />
            <StatTile label="Energy (week)" value={formatAverage(weeklyAverages.energy)} sub="Daily average, 1-5" />
            <StatTile label="Mood (week)" value={formatAverage(weeklyAverages.mood)} sub="Daily average, 1-5" />
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <Link to="/fitness/sleep" className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold pointer-coarse:min-h-11">Sleep detail</Link>
            <Link to="/fitness/nutrition" className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold pointer-coarse:min-h-11">Nutrition detail</Link>
            <Link to="/fitness/rings" className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold pointer-coarse:min-h-11">Activity rings</Link>
            {weekly && <span className="inline-flex min-h-9 items-center text-[10px] text-slate-500">{weekly.days_logged} day{weekly.days_logged === 1 ? '' : 's'} logged this week</span>}
          </div>
          <p className="mt-2 text-[10px] text-slate-500">Sleep, activity and food come from the same private Health profile. Nothing here is shared unless you choose it.</p>
        </section>

        <section id="cycle-settings" className="glass-panel rounded-2xl border border-white/5 p-4 sm:p-5" data-testid="cycle-settings">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-[11px] text-slate-400 uppercase tracking-wider font-semibold">Reminders and settings</h2>
            <button type="button" onClick={() => setShowSettings((v) => !v)} className="inline-flex min-h-9 items-center px-2 text-xs text-slate-400 hover:text-white pointer-coarse:min-h-11">{showSettings ? 'Hide' : 'Show'}</button>
          </div>
          <div className={`mt-3 space-y-4 ${showSettings ? '' : 'hidden sm:block'}`}>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="text-[10px] text-slate-500">Average cycle (days)
                <input type="number" min={15} max={90} value={avgCycle || (data?.average_cycle_length ? String(data.average_cycle_length) : '')} onChange={(e) => setAvgCycle(e.target.value)} placeholder="learned" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
              </label>
              <label className="text-[10px] text-slate-500">Average period (days)
                <input type="number" min={1} max={20} value={avgPeriod || (data?.average_period_length ? String(data.average_period_length) : '')} onChange={(e) => setAvgPeriod(e.target.value)} placeholder="learned" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
              </label>
            </div>
            <div className="flex flex-wrap gap-2">
              <button type="button" onClick={() => settingsMutation.mutate({ average_cycle_length: avgCycle ? Number(avgCycle) : null, average_period_length: avgPeriod ? Number(avgPeriod) : null })} disabled={settingsMutation.isPending} className="glass-button inline-flex min-h-9 items-center gap-1.5 px-3 text-xs font-semibold disabled:opacity-50 pointer-coarse:min-h-11">
                {settingsMutation.isPending ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />} Save settings
              </button>
              <button type="button" onClick={() => settingsMutation.mutate({ enabled: false })} disabled={settingsMutation.isPending} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg px-3 text-xs text-slate-400 hover:text-red-300 disabled:opacity-50 pointer-coarse:min-h-11">Turn off tracking</button>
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

            {!data?.is_minor && (
              <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
                <h3 className="text-[11px] font-semibold text-slate-300">Fertile window (adults only)</h3>
                <p className="mt-1 text-[10px] text-slate-500">Off by default. Estimate, not contraception.</p>
                <label className="mt-2 flex items-center gap-2 text-xs text-slate-300">
                  <input type="checkbox" checked={Boolean(data?.show_fertile_window)} onChange={(e) => settingsMutation.mutate({ show_fertile_window: e.target.checked })} />
                  Show fertile window estimate
                </label>
              </div>
            )}

            <div className="rounded-xl border border-white/5 bg-white/[0.02] p-3">
              <h3 className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-300"><Share2 size={13} /> Sharing</h3>
              <p className="mt-1 text-[10px] text-slate-500">Off by default. A shared person sees only the current phase and next-period estimate, never symptoms, flow, or notes.</p>
              {data?.is_minor ? (
                <div className="mt-2 space-y-2">
                  <label className="block text-[10px] text-slate-500">Mother / trusted adult
                    <input value={guardian || data?.guardian_username || ''} onChange={(e) => setGuardian(e.target.value)} placeholder="username" className="glass-input mt-1 h-9 w-full px-2 text-xs pointer-coarse:h-10" />
                  </label>
                  <button type="button" onClick={() => settingsMutation.mutate({ guardian_username: guardian.trim() || null })} disabled={settingsMutation.isPending} className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold disabled:opacity-50 pointer-coarse:min-h-11">Save guardian</button>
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
                  <button type="button" onClick={() => shareMutation.mutate({ viewer: shareViewer, enabled: true })} disabled={!shareViewer || shareMutation.isPending} className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold disabled:opacity-50 pointer-coarse:min-h-11">Share</button>
                </div>
              )}
              {cycleShares.length > 0 && (
                <ul className="mt-2 space-y-1">
                  {cycleShares.map((entry) => (
                    <li key={entry.viewer} className="flex items-center justify-between rounded-lg border border-white/5 bg-white/[0.02] px-2 py-1.5 text-[11px] text-slate-300">
                      <span>{entry.viewer}</span>
                      <button type="button" aria-label={`Stop sharing cycle data with ${entry.viewer}`} onClick={() => shareMutation.mutate({ viewer: entry.viewer, enabled: false })} className="inline-flex items-center justify-center text-slate-500 hover:text-red-300 pointer-coarse:min-h-11 pointer-coarse:min-w-11"><X size={12} /></button>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {belovedSupportStatus.data?.available && belovedSupportStatus.data?.role === 'mother' && !data?.is_minor && (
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
                <a href="/api/health/export" className="glass-button inline-flex min-h-9 items-center px-3 text-xs font-semibold pointer-coarse:min-h-11">Export data</a>
                <Link to="/fitness?tab=health" className="inline-flex min-h-9 items-center px-3 text-xs text-slate-400 hover:text-white pointer-coarse:min-h-11">Health settings</Link>
              </div>
            </div>
          </div>
        </section>
      </div>
    </DetailPage>
  );
}
