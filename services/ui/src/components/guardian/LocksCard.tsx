import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Bar, CartesianGrid, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { AlertTriangle, LockKeyhole, ShieldAlert } from 'lucide-react';
import { api } from '../../services/api';
import { appName, duration } from '../../lib/phoneUsageFormat';
import { collectionNotices } from '../../lib/collectorHealth';
import { errorText } from '../../lib/errorText';
import { useMemberDeviceNoun } from '../../hooks/useDeviceNoun';
import MemberCard from '../member/MemberCard';
import BottomSheet from '../ui/BottomSheet';
import type { GuardianLocks, GuardianLockSession, GuardianUnlockRecord } from '../../types/api';
import { LOCK_REASONS, UNLOCK_KIND_WORDS, chartRows, lockEnding, lockWhen, reasonWord } from './lockHistory';

const OPEN_LOCK_REFRESH_MS = 5000;
const SHOWN_SESSIONS = 6;
const MUTED = '#94a3b8';
const BUTTON = 'min-h-9 pointer-coarse:min-h-11 rounded-xl border border-white/10 bg-white/5 px-3 text-xs font-semibold text-slate-200 hover:bg-white/10';

function Chips({ history }: { history: GuardianLocks }) {
  const { summary, days } = history;
  const period = days === 7 ? 'this week' : `in the last ${days} days`;
  const chips: string[] = [];
  chips.push(`${summary.locks} lock${summary.locks === 1 ? '' : 's'}`);
  if (summary.locked_minutes > 0) chips.push(`${duration(summary.locked_minutes * 60000)} locked`);
  chips.push(`Unlocked by a parent ${summary.parent_unlocks}× ${period}`);
  if (summary.top_blocked_app) chips.push(`Most blocked: ${appName(summary.top_blocked_app)}`);
  if (summary.average_unlock_minutes !== null) chips.push(`A parent unlocked after ${duration(summary.average_unlock_minutes * 60000)} on average`);
  return (
    <div className="flex min-w-0 flex-wrap gap-1.5" data-testid="locks-chips">
      {chips.map((chip) => (
        <span key={chip} className="max-w-full break-words rounded-full border border-white/10 bg-white/[0.04] px-2.5 py-1 text-[11px] text-slate-300">
          {chip}
        </span>
      ))}
    </div>
  );
}

function LockChart({ history }: { history: GuardianLocks }) {
  const rows = chartRows(history);
  const reasonsHere = LOCK_REASONS.filter((r) => history.summary.by_reason[r.key]);
  const title = `Locks per day by reason, and parent unlocks, the last ${history.days} days`;
  return (
    <figure className="space-y-2" data-testid="locks-chart">
      <div style={{ height: 160 }} role="img" aria-label={title}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={rows} margin={{ top: 8, right: 4, bottom: 0, left: -22 }} barCategoryGap="24%">
            <CartesianGrid vertical={false} stroke="rgba(148,163,184,0.10)" />
            <XAxis dataKey="label" tick={{ fill: MUTED, fontSize: 10 }} axisLine={false} tickLine={false} interval={0} />
            <YAxis tick={{ fill: MUTED, fontSize: 10 }} axisLine={false} tickLine={false} width={30} allowDecimals={false} />
            <Tooltip
              cursor={{ fill: 'rgba(148,163,184,0.08)' }}
              content={({ active, payload, label }) => {
                if (!active || !payload?.length) return null;
                const counts = payload.filter((p) => Number(p.value) > 0);
                return (
                  <div className="rounded-lg border border-white/10 bg-slate-900/95 px-2 py-1 text-[11px] text-slate-100">
                    <p className="font-semibold">{label}</p>
                    {counts.map((p) => (
                      <p key={String(p.dataKey)}>{p.name}: {Number(p.value)}</p>
                    ))}
                    {!counts.length && <p>No locks</p>}
                  </div>
                );
              }}
            />
            {reasonsHere.map((reason) => (
              <Bar key={reason.key} dataKey={reason.key} name={reason.label} stackId="locks" fill={reason.color} isAnimationActive={false} />
            ))}
            <Line type="monotone" dataKey="parent_unlocks" name="Parent unlocks" stroke="#f8fafc" strokeWidth={2} dot={{ r: 2, fill: '#f8fafc' }} isAnimationActive={false} />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-slate-400">
        {reasonsHere.map((reason) => (
          <span key={reason.key} className="inline-flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-sm" style={{ backgroundColor: reason.color }} aria-hidden />
            {reason.label}
          </span>
        ))}
        <span className="inline-flex items-center gap-1.5">
          <svg width="16" height="4" aria-hidden><line x1="0" y1="2" x2="16" y2="2" stroke="#f8fafc" strokeWidth="2" /></svg>
          Parent unlocks
        </span>
      </figcaption>
      <ul className="sr-only">
        {rows.map((row) => (
          <li key={String(row.day)}>
            {String(row.label)}: {reasonsHere.map((r) => `${r.label} ${Number(row[r.key]) || 0}`).join(', ')}, parent unlocks {Number(row.parent_unlocks) || 0}
          </li>
        ))}
      </ul>
    </figure>
  );
}

function SessionRow({ session, unlocks }: { session: GuardianLockSession; unlocks: GuardianUnlockRecord[] }) {
  return (
    <li className="min-w-0 rounded-xl border border-white/5 bg-white/[0.02] p-2.5" data-testid={`lock-session-${session.id}`}>
      <div className="flex min-w-0 items-start justify-between gap-2">
        <p className="min-w-0 break-words text-xs font-semibold text-white">
          {reasonWord(session.reason)} <span className="font-normal text-slate-400">| {lockWhen(session.start, session.end)}</span>
        </p>
        {session.duration_minutes !== null && session.duration_minutes > 0 && (
          <span className="shrink-0 text-[10px] text-slate-500">{duration(session.duration_minutes * 60000)}</span>
        )}
      </div>
      <p className="mt-0.5 break-words text-[11px] text-slate-400">
        {lockEnding(session, unlocks)}
        {session.unlocked_by && session.unlocked_kind && session.how !== 'parent_unlock' && session.how !== 'time_granted'
          ? ` | ${session.unlocked_by} (${UNLOCK_KIND_WORDS[session.unlocked_kind] || session.unlocked_kind})`
          : ''}
      </p>
      {session.source === 'offline' && <p className="text-[10px] text-amber-300/80">The device decided this while offline.</p>}
    </li>
  );
}

/**
 * A child's lock history for their parents (GET /api/guardian/locks/{user}):
 * the last week's locks by reason with parent unlocks on top, the recent
 * sessions in words, and what the guard blocked most. A device that lost
 * Usage Access is named here, because it is why a lock would go unrecorded.
 */
export default function LocksCard({ username, name }: { username: string; name: string }) {
  const noun = useMemberDeviceNoun(username);
  const [all, setAll] = useState(false);
  const { data, isLoading, error } = useQuery({
    // Under 'screen-time', so giving time, pausing or changing a rule reloads this too.
    queryKey: ['screen-time', username, 'locks', 7],
    queryFn: () => api.getGuardianLocks(username, 7),
    retry: false,
    staleTime: 60 * 1000,
    // The device reports its own unlock a moment after the parent's tap, so an open lock is asked about again.
    refetchInterval: (query) => (query.state.data?.sessions.some((s) => s.open && !s.end) ? OPEN_LOCK_REFRESH_MS : false),
  });
  const health = useQuery({
    queryKey: ['guardian-collector-health', username],
    queryFn: () => api.getGuardianCollectorHealth(username),
    retry: false,
    staleTime: 60 * 1000,
  });
  const notices = collectionNotices(health.data, name, noun);

  const sessions = data?.sessions ?? [];
  const shown = sessions.slice(0, SHOWN_SESSIONS);
  const hasAnything = Boolean(data && (sessions.length || (data.app_blocks.length ?? 0)));

  return (
    <MemberCard
      title="Locks & unlocks"
      icon={LockKeyhole}
      tone="text-emerald-300"
      testId="locks-card"
      wide
      aside={data ? `${data.summary.locks} in ${data.days} days` : undefined}
      isLoading={isLoading}
      error={error ? errorText(error, `${name}'s lock history could not be loaded.`) : null}
      empty={!hasAnything ? `Nothing locked ${name}'s ${noun} in the last 7 days.` : null}
    >
      {data && (
        <div className="min-w-0 space-y-3">
          {notices.length > 0 && (
            <div className="space-y-1.5 rounded-xl border border-amber-400/25 bg-amber-400/[0.06] p-2.5" role="status" data-testid="locks-health">
              {notices.map((notice) => (
                <p key={notice.key} className="flex items-start gap-1.5 break-words text-[11px] leading-relaxed text-amber-100">
                  <ShieldAlert size={13} className="mt-0.5 shrink-0" aria-hidden />
                  <span>{notice.text}</span>
                </p>
              ))}
            </div>
          )}
          <Chips history={data} />
          <LockChart history={data} />
          <section className="min-w-0 space-y-2" aria-label="Recent locks">
            <div className="flex items-center justify-between gap-2">
              <h4 className="text-xs font-bold uppercase tracking-wider text-slate-300">Recent locks</h4>
              {sessions.length > SHOWN_SESSIONS && (
                <button type="button" className={BUTTON} onClick={() => setAll(true)} data-testid="locks-show-all">
                  All {sessions.length}
                </button>
              )}
            </div>
            <ul className="space-y-1.5">
              {shown.map((session) => <SessionRow key={session.id} session={session} unlocks={data.unlocks} />)}
            </ul>
          </section>
          {data.summary.blocked_apps.length > 0 && (
            <p className="flex min-w-0 items-start gap-1.5 break-words text-[11px] text-slate-400" data-testid="locks-blocked-apps">
              <AlertTriangle size={13} className="mt-0.5 shrink-0 text-amber-300" aria-hidden />
              <span>
                Blocked most: {data.summary.blocked_apps.slice(0, 3).map((app) => `${appName(app.package)} ${app.blocks}×`).join(', ')}
              </span>
            </p>
          )}
        </div>
      )}
      <BottomSheet open={all} onClose={() => setAll(false)} title={`${name}'s locks`} testId="locks-sheet">
        <ul className="space-y-1.5 px-1.5 pb-1">
          {sessions.map((session) => <SessionRow key={session.id} session={session} unlocks={data?.unlocks ?? []} />)}
        </ul>
      </BottomSheet>
    </MemberCard>
  );
}
