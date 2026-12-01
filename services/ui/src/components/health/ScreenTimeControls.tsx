import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CalendarClock } from 'lucide-react';
import { isAxiosError } from 'axios';
import toast from 'react-hot-toast';
import Toggle from '../ui/Toggle';
import { api } from '../../services/api';
import { duration } from '../../lib/phoneUsageFormat';
import { WEEKDAYS, WEEKDAY_LABELS, limitFor, schoolDays, statusQuery } from '../../lib/memberPage';
import MemberCard from '../member/MemberCard';
import type { ScreenRules, Weekday } from '../../types/api';

/**
 * A parent's screen-time schedule for one child (Phase 11 step 4, Family
 * Link's weekly view): a row per day with that day's limit and whether it is
 * a school day, the everyday and weekend limits the rows fall back to, and
 * the bedtime and school routines. Pause, bonus time and requests sit at the
 * top of the family member page; app and web rules in Apps & web.
 */

type Draft = {
  daily: string;
  weekend: string;
  days: Partial<Record<Weekday, string>>;
  school: Weekday[];
  bedtimeStart: string;
  bedtimeEnd: string;
  schoolStart: string;
  schoolEnd: string;
};

function draftFrom(rules: ScreenRules): Draft {
  return {
    daily: rules.daily_limit_min !== undefined ? String(rules.daily_limit_min) : '',
    weekend: rules.weekend_limit_min !== undefined ? String(rules.weekend_limit_min) : '',
    days: Object.fromEntries(Object.entries(rules.day_limits || {}).map(([d, m]) => [d, String(m)])),
    school: schoolDays(rules),
    bedtimeStart: rules.bedtime_start || '',
    bedtimeEnd: rules.bedtime_end || '',
    schoolStart: rules.school_start || '',
    schoolEnd: rules.school_end || '',
  };
}

const minutes = (value: string | undefined) =>
  value === undefined || value.trim() === '' ? undefined : Math.max(0, Math.min(1440, Math.round(Number(value))));

function rulesFrom(draft: Draft, current: ScreenRules): ScreenRules {
  // The full rules go back each time: the server replaces them as a whole.
  const rest: ScreenRules = { ...current };
  delete rest.paused;
  delete rest.paused_until;
  const days = Object.fromEntries(
    WEEKDAYS.map((d) => [d, minutes(draft.days[d])]).filter(([, m]) => m !== undefined),
  ) as Partial<Record<Weekday, number>>;
  return {
    ...rest,
    daily_limit_min: minutes(draft.daily),
    weekend_limit_min: minutes(draft.weekend),
    day_limits: Object.keys(days).length ? days : undefined,
    school_days: draft.school,
    bedtime_start: draft.bedtimeStart && draft.bedtimeEnd ? draft.bedtimeStart : undefined,
    bedtime_end: draft.bedtimeStart && draft.bedtimeEnd ? draft.bedtimeEnd : undefined,
    school_start: draft.schoolStart && draft.schoolEnd ? draft.schoolStart : undefined,
    school_end: draft.schoolStart && draft.schoolEnd ? draft.schoolEnd : undefined,
  };
}

const input = 'mt-1.5 min-h-11 w-full rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-slate-100 focus:border-amber-400/50 focus:outline-none';

export default function ScreenTimeControls({ username, name, suggestedLimit }: { username: string; name: string; suggestedLimit?: number }) {
  const queryClient = useQueryClient();
  const { data: status, isLoading, isError } = useQuery(statusQuery(username));
  // The saved rules until the parent edits a field. A suggestion offered by
  // the metrics card only fills the editor (the parent still reviews and
  // saves it); Guardian remounts this with a new key when the suggestion
  // changes, so the prefill arrives without a state-setting effect.
  const [edited, setDraft] = useState<Draft | null>(null);
  const draft = edited ?? (status ? draftFrom(
    suggestedLimit === undefined ? status.rules : { ...status.rules, daily_limit_min: suggestedLimit },
  ) : null);
  const save = useMutation({
    mutationFn: (rules: ScreenRules) => api.setScreenRules(username, rules),
    onSuccess: () => {
      setDraft(null);
      toast.success(`${name}'s schedule is saved`);
      void queryClient.invalidateQueries({ queryKey: ['screen-time', username] });
    },
  });
  const failure = isAxiosError(save.error) ? (save.error.response?.data as { detail?: string })?.detail || 'That did not save.' : save.error ? 'That did not save.' : null;

  // What each row would be with the draft applied, so a blank day shows what it falls back to.
  const preview = draft && status ? rulesFrom(draft, status.rules) : undefined;
  const field = (key: 'daily' | 'weekend' | 'bedtimeStart' | 'bedtimeEnd' | 'schoolStart' | 'schoolEnd', label: string, type: 'number' | 'time') =>
    draft && (
      <label className="block min-w-0 text-[11px] font-medium text-slate-300">
        {label}
        <input
          type={type}
          min={type === 'number' ? 0 : undefined}
          max={type === 'number' ? 1440 : undefined}
          inputMode={type === 'number' ? 'numeric' : undefined}
          value={draft[key]}
          onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
          className={input}
        />
      </label>
    );

  return (
    <MemberCard
      title={`${name}'s week`}
      icon={CalendarClock}
      tone="text-amber-300"
      testId="screen-time-controls"
      wide
      isLoading={isLoading}
      error={isError ? 'The schedule could not be loaded.' : null}
      empty={status && !status.can_manage ? 'Only their parents can change this.' : null}
      aside={
        edited ? (
          <span className="rounded-full border border-amber-400/40 bg-amber-400/10 px-2 py-0.5 text-amber-200" data-testid="screen-time-unsaved">Unsaved</span>
        ) : status?.bonus_min ? `+${status.bonus_min} min bonus today` : undefined
      }
    >
      {draft && status && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-2.5">
            {field('daily', 'Every day (min)', 'number')}
            {field('weekend', 'Weekends (min)', 'number')}
          </div>
          <div className="overflow-x-auto rounded-xl border border-white/10 bg-white/[0.02] p-2.5 sm:p-3.5">
            <table className="w-full text-xs" data-testid="weekly-schedule">
              <thead>
                <tr className="border-b border-white/10 text-left text-[10px] uppercase tracking-wider text-slate-400">
                  <th className="pb-2 font-semibold">Day</th>
                  <th className="pb-2 font-semibold">Limit (min)</th>
                  <th className="pb-2 text-right font-semibold">School day</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/5">
                {WEEKDAYS.map((d) => {
                  const effective = limitFor(preview, d);
                  const school = draft.school.includes(d);
                  return (
                    <tr key={d} data-testid={`schedule-${d}`}>
                      <th scope="row" className="py-2 pr-2 text-left font-medium text-slate-200">
                        {/* Three letters on a phone leave the limit field room to show its fallback. */}
                        <span className="sm:hidden" aria-hidden>{WEEKDAY_LABELS[d].slice(0, 3)}</span>
                        <span className="hidden sm:inline">{WEEKDAY_LABELS[d]}</span>
                        <span className="sr-only sm:hidden">{WEEKDAY_LABELS[d]}</span>
                      </th>
                      <td className="py-2 pr-2">
                        <input
                          type="number"
                          min={0}
                          max={1440}
                          inputMode="numeric"
                          aria-label={`${WEEKDAY_LABELS[d]} limit in minutes`}
                          placeholder={effective === null ? 'no limit' : `${effective} (${duration(effective * 60000)})`}
                          value={draft.days[d] ?? ''}
                          onChange={(e) => setDraft({ ...draft, days: { ...draft.days, [d]: e.target.value } })}
                          className="min-h-11 w-full rounded-xl border border-white/10 bg-white/5 px-3 text-sm text-slate-100 placeholder:text-slate-500 focus:border-amber-400/50 focus:outline-none"
                        />
                      </td>
                      <td className="py-2 text-right">
                        <span className="inline-flex justify-end pr-1">
                          <Toggle
                            checked={school}
                            ariaLabel={`${WEEKDAY_LABELS[d]} is a school day`}
                            testId={`school-day-${d}`}
                            onChange={() => setDraft({ ...draft, school: school ? draft.school.filter((x) => x !== d) : [...draft.school, d] })}
                          />
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div className="grid grid-cols-1 gap-2.5 lg:grid-cols-2">
            <fieldset className="rounded-xl border border-white/10 bg-white/[0.02] p-3">
              <legend className="px-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">Bedtime</legend>
              <div className="grid grid-cols-2 gap-2.5">
                {field('bedtimeStart', 'Bedtime starts', 'time')}
                {field('bedtimeEnd', 'Bedtime ends', 'time')}
              </div>
            </fieldset>
            <fieldset className="rounded-xl border border-white/10 bg-white/[0.02] p-3">
              <legend className="px-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">School hours</legend>
              <div className="grid grid-cols-2 gap-2.5">
                {field('schoolStart', 'School starts', 'time')}
                {field('schoolEnd', 'School ends', 'time')}
              </div>
            </fieldset>
          </div>
          <p className="text-[11px] text-slate-500">Leave both times of a routine blank to switch it off.</p>
          <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
            {failure && <p className="mr-auto text-xs text-amber-300" role="alert">{failure}</p>}
            {edited && (
              <button
                type="button"
                disabled={save.isPending}
                onClick={() => setDraft(null)}
                className="min-h-11 rounded-xl px-3 text-xs text-slate-400 hover:text-slate-200"
                data-testid="screen-time-discard"
              >
                Discard
              </button>
            )}
            <button
              type="button"
              disabled={save.isPending || !edited}
              onClick={() => save.mutate(rulesFrom(draft, status.rules))}
              className="glass-button min-h-11 rounded-xl px-4 text-xs font-semibold disabled:opacity-50"
              data-testid="screen-time-save"
            >
              {save.isPending ? 'Saving...' : edited ? 'Save schedule' : 'Saved'}
            </button>
          </div>
        </div>
      )}
    </MemberCard>
  );
}
