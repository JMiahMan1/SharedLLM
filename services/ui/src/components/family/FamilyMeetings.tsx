import { useEffect, useState, type FormEvent } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CalendarPlus, Play, Star, Square, X } from 'lucide-react';
import BottomSheet from '../ui/BottomSheet';
import { api } from '../../services/api';
import { useHaptics } from '../../hooks/useHaptics';
import { useFamilyMembers, type FamilyMember } from '../chat/familyDirectory';
import { useAuth } from '../../context/AuthContext';
import toast from 'react-hot-toast';
import type { FamilyHouseholdMeeting, FamilyHouseholdMeetingsResponse } from '../../types/api';

const MEETING_STATUS_TONE: Record<string, string> = {
  scheduled: 'border-sky-400/40 bg-sky-400/10 text-sky-200',
};

const MEETING_WEEKDAYS = [
  { value: '', label: 'Just this time' },
  { value: 'monday', label: 'Every Monday' },
  { value: 'tuesday', label: 'Every Tuesday' },
  { value: 'wednesday', label: 'Every Wednesday' },
  { value: 'thursday', label: 'Every Thursday' },
  { value: 'friday', label: 'Every Friday' },
  { value: 'saturday', label: 'Every Saturday' },
  { value: 'sunday', label: 'Every Sunday' },
];

/** `YYYY-MM-DDTHH:mm` for a datetime-local input: the household's wall clock. */
function toLocalInputValue(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** When the sheet opens, offer the soonest good evening: today 7pm, else tomorrow. */
function defaultMeetingStart(): string {
  const d = new Date();
  d.setHours(19, 0, 0, 0);
  if (d.getTime() <= Date.now()) d.setDate(d.getDate() + 1);
  return toLocalInputValue(d);
}

/** `Fri Dec 04 | 7:00 PM`: one line a phone can read in a blink. */
function formatMeetingWhen(value: string | null | undefined): string {
  if (!value) return 'Any time';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return 'Any time';
  const date = d.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric' });
  const time = d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
  return `${date} | ${time}`;
}

/** What the schedule sheet sends to the gateway; the calendar add rides along. */
interface ScheduleMeetingBody {
  title?: string;
  agenda?: string;
  start_time?: string;
  duration_minutes?: number;
  repeat_weekly_on?: string;
  invitees?: string[];
  notes?: string;
  decision?: string;
  conversation_token?: string;
}

/**
 * The "Schedule household meeting" sheet: title and agenda, when it starts,
 * how long it runs and how often, invite the family, and the meeting becomes a
 * calendar event, a shared note and (with a Talk room) an agenda card.
 */
function ScheduleMeetingSheet({
  open,
  onClose,
  members,
  me,
  onSubmit,
  pending,
}: {
  open: boolean;
  onClose: () => void;
  members: FamilyMember[];
  me: string | null;
  onSubmit: (body: ScheduleMeetingBody) => void;
  pending: boolean;
}) {
  const [title, setTitle] = useState('');
  const [agenda, setAgenda] = useState('');
  const [startTime, setStartTime] = useState(defaultMeetingStart);
  const [durationMinutes, setDurationMinutes] = useState('60');
  const [repeatWeeklyOn, setRepeatWeeklyOn] = useState('');
  const [invitees, setInvitees] = useState<string[]>([]);
  const [notes, setNotes] = useState('');

  // A fresh draft every time the sheet opens; a saved plan is re-sent as a new meeting.
  useEffect(() => {
    if (!open) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- fresh draft per open
    setTitle('');
    setAgenda('');
    setStartTime(defaultMeetingStart());
    setDurationMinutes('60');
    setRepeatWeeklyOn('');
    setInvitees([]);
    setNotes('');
  }, [open]);

  const toggleInvitee = (username: string) =>
    setInvitees((prev) => (prev.includes(username) ? prev.filter((u) => u !== username) : [...prev, username]));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!title || !startTime) return;
    onSubmit({
      title,
      agenda: agenda.trim() || undefined,
      start_time: new Date(startTime).toISOString(),
      duration_minutes: Number(durationMinutes) > 0 ? Number(durationMinutes) : 60,
      repeat_weekly_on: repeatWeeklyOn || undefined,
      invitees: invitees.length > 0 ? invitees : undefined,
      notes: notes.trim() || undefined,
    });
  };

  const inviteable = members.filter((m) => m.username && m.username.toLowerCase() !== (me ?? '').toLowerCase());

  return (
    <BottomSheet open={open} onClose={onClose} title="Schedule household meeting" testId="family-schedule-meeting-sheet">
      <form className="space-y-3 py-1" onSubmit={submit} data-testid="family-schedule-meeting-form">
        <label className="block">
          <span className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-400">Title</span>
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Family sync"
            data-testid="family-meeting-title"
            className="glass-input min-h-11 w-full text-base sm:text-sm"
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-400">Agenda</span>
          <textarea
            value={agenda}
            onChange={(e) => setAgenda(e.target.value)}
            placeholder="What this meeting is about"
            rows={2}
            data-testid="family-meeting-agenda"
            className="glass-input min-h-16 w-full text-base sm:text-sm"
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-400">Starts</span>
          <input
            type="datetime-local"
            value={startTime}
            onChange={(e) => setStartTime(e.target.value)}
            data-testid="family-meeting-start"
            className="glass-input min-h-11 w-full text-base sm:text-sm"
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-400">Minutes</span>
          <input
            value={durationMinutes}
            onChange={(e) => setDurationMinutes(e.target.value)}
            data-testid="family-meeting-duration"
            className="glass-input min-h-11 w-full text-base sm:text-sm"
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-400">Repeats</span>
          <select
            value={repeatWeeklyOn}
            onChange={(e) => setRepeatWeeklyOn(e.target.value)}
            data-testid="family-meeting-repeat"
            className="glass-input min-h-11 w-full text-base sm:text-sm"
          >
            {MEETING_WEEKDAYS.map((day) => (
              <option key={day.value} value={day.value}>
                {day.label}
              </option>
            ))}
          </select>
        </label>
        <div role="group" aria-label="Invite">
          <span className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-400">
            Invite
          </span>
          <div className="mt-1 flex flex-wrap gap-1.5">
            {inviteable.map((member) => {
              const chosen = invitees.includes(member.username!);
              return (
                <button
                  type="button"
                  key={member.username}
                  onClick={() => toggleInvitee(member.username!)}
                  aria-pressed={chosen}
                  data-testid={`family-meeting-invite-${member.username}`}
                  className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold transition ${chosen ? 'border-emerald-400/40 bg-emerald-500/15 text-emerald-100' : 'border-white/10 bg-white/5 text-slate-400 hover:bg-white/10'}`}
                >
                  {member.display_name || member.username}
                </button>
              );
            })}
          </div>
        </div>
        <label className="block">
          <span className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-400">Notes (optional)</span>
          <textarea
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Shared notes saved to the Notes folder"
            rows={2}
            data-testid="family-meeting-notes"
            className="glass-input min-h-16 w-full text-base sm:text-sm"
          />
        </label>
        <div className="flex items-center justify-between pt-1">
          <button
            type="button"
            onClick={onClose}
            disabled={pending}
            className="inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 text-xs font-semibold text-slate-300 transition disabled:opacity-50"
          >
            <X size={12} /> Cancel
          </button>
          <button
            type="submit"
            disabled={pending || !title || !startTime}
            className="inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-purple-400/40 bg-gradient-to-br from-purple-500 to-indigo-600 px-3 text-xs font-semibold text-white transition disabled:opacity-50"
          >
            <CalendarPlus size={12} /> Schedule meeting
          </button>
        </div>
      </form>
    </BottomSheet>
  );
}

function HouseholdMeetingCard({ meeting, me }: { meeting: FamilyHouseholdMeeting; me: string | null }) {
  const queryClient = useQueryClient();
  const { trigger } = useHaptics();
  const answer = useMutation({
    mutationFn: (response: 'join' | 'decline') => api.rsvpFamilyHouseholdMeeting(meeting.id, response),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['family-household-meetings'] }),
    onError: () => void trigger('error'),
  });
  const cancel = useMutation({
    mutationFn: () => api.cancelFamilyHouseholdMeeting(meeting.id),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ['family-household-meetings'] }),
    onError: () => void trigger('error'),
  });

  const organiser = String(meeting.organiser || '');
  const isOrganiser = Boolean(me && organiser.toLowerCase() === me.toLowerCase());
  const invited = (meeting.invitees ?? []).some((invitee) => invitee.toLowerCase() === (me ?? '').toLowerCase());
  const myResponse = me ? String(meeting.rsvp?.[me] ?? meeting.rsvp?.[me.toLowerCase()] ?? '') : '';

  return (
    <li
      className="rounded-2xl border border-white/10 bg-white/5 p-3"
      data-testid={`family-household-meeting-${meeting.id}`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="truncate text-sm font-bold text-slate-100">{meeting.title}</p>
          <p className="mt-0.5 text-[11px] text-slate-400" data-testid={`family-household-meeting-when-${meeting.id}`}>
            {formatMeetingWhen(meeting.next_occurrence)}
            {meeting.repeat_weekly_on ? ` | every ${meeting.repeat_weekly_on}` : ''}
          </p>
          {meeting.agenda && (
            <p className="mt-0.5 text-[11px] line-clamp-1 text-slate-400" data-testid={`family-household-meeting-agenda-${meeting.id}`}>
              {meeting.agenda}
            </p>
          )}
        </div>
        <span
          className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${MEETING_STATUS_TONE[meeting.status] ?? MEETING_STATUS_TONE.scheduled}`}
        >
          {meeting.status}
        </span>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-300">
        <span>{meeting.duration_minutes} min</span>
        {meeting.notes && <span className="flex items-center gap-1"><Star size={10} fill="currentColor" /> Agenda in notes</span>}
      </div>
      {(meeting.invitees ?? []).length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {(meeting.invitees ?? []).map((invitee) => {
            const response = String(meeting.rsvp?.[invitee] ?? meeting.rsvp?.[invitee.toLowerCase()] ?? '');
            const tone =
              response === 'join'
                ? 'border-emerald-400/30 bg-emerald-500/10 text-emerald-200'
                : response === 'decline'
                  ? 'border-rose-400/30 bg-rose-500/10 text-rose-200'
                  : 'border-white/10 bg-white/5 text-slate-400';
            return (
              <span key={invitee} className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${tone}`} data-testid={`family-household-meeting-rsvp-${invitee}`}>
                {invitee}
                {response ? ` | ${response === 'join' ? 'in' : 'out'}` : ''}
              </span>
            );
          })}
        </div>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {isOrganiser ? (
          <button
            type="button"
            disabled={cancel.isPending}
            onClick={() => cancel.mutate()}
            className="inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-rose-400/30 bg-rose-500/10 px-3 text-xs font-semibold text-rose-100 transition hover:bg-rose-500/20 disabled:opacity-50"
            data-testid={`family-household-meeting-cancel-${meeting.id}`}
          >
            <Square size={12} /> Cancel meeting
          </button>
        ) : invited && !myResponse ? (
          <>
            <button
              type="button"
              disabled={answer.isPending}
              onClick={() => answer.mutate('join')}
              className="inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-emerald-400/40 bg-emerald-500/15 px-3 text-xs font-semibold text-emerald-100 transition hover:bg-emerald-500/25 disabled:opacity-50"
              data-testid={`family-household-meeting-join-${meeting.id}`}
            >
              <Play size={12} /> Join
            </button>
            <button
              type="button"
              disabled={answer.isPending}
              onClick={() => answer.mutate('decline')}
              className="inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-rose-400/30 bg-rose-500/10 px-3 text-xs font-semibold text-rose-100 transition hover:bg-rose-500/20 disabled:opacity-50"
              data-testid={`family-household-meeting-decline-${meeting.id}`}
            >
              <X size={12} /> Can&apos;t make it
            </button>
          </>
        ) : invited && myResponse ? (
          <span className="text-[11px] font-semibold text-slate-300" data-testid={`family-household-meeting-mine-${meeting.id}`}>
            {myResponse === 'join' ? 'You are in, see you there.' : "You can't make it."}
          </span>
        ) : null}
        {cancel.isError && <span className="text-[11px] text-rose-300">Could not cancel that meeting.</span>}
      </div>
    </li>
  );
}

/**
 * Household meetings: when the family gathers. Schedule a meeting (title and
 * agenda, when it starts, who comes), see the upcoming ones, RSVP or cancel.
 * The agenda rides the shared notes service, and an agenda card lands in a
 * Talk room when a conversation token is attached.
 */
export default function FamilyMeetings() {
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const queryClient = useQueryClient();
  const { trigger } = useHaptics();
  const { user } = useAuth();
  const me = user?.username ?? null;
  const familyMembers = useFamilyMembers();

  const { data: meetingsData } = useQuery<FamilyHouseholdMeetingsResponse>({
    queryKey: ['family-household-meetings'],
    queryFn: () => api.getFamilyHouseholdMeetings(),
    staleTime: 60_000,
    retry: false,
  });
  const meetings: FamilyHouseholdMeeting[] = meetingsData?.detail?.meetings ?? [];

  const scheduleMeeting = useMutation({
    mutationFn: (body: ScheduleMeetingBody) => api.createFamilyHouseholdMeeting(body),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: ['family-household-meetings'] });
      setScheduleOpen(false);
      toast.success(result.message || 'Household meeting scheduled.');
      void trigger('success');
    },
    onError: (error: Error) => toast.error(error.message || 'Could not schedule that meeting.'),
  });

  return (
    <div className="space-y-4" data-testid="family-household-meetings">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-sm font-bold text-slate-200">Household meetings</h2>
        <button
          type="button"
          onClick={() => setScheduleOpen(true)}
          className="inline-flex min-h-11 items-center justify-center gap-1.5 rounded-xl border border-white/10 bg-white/5 px-3 text-xs font-semibold text-slate-200 hover:bg-white/10 transition"
          data-testid="family-schedule-meeting-button"
        >
          <CalendarPlus size={12} /> Schedule
        </button>
      </div>
      <ul className="divide-y divide-white/10 rounded-xl border border-white/10 bg-white/5">
        {meetings.length === 0 ? (
          <li className="p-4 text-center">
            <p className="text-[11px] text-slate-400">No household meetings yet. Schedule one to gather the family.</p>
          </li>
        ) : (
          meetings.map((meeting) => (
            <HouseholdMeetingCard key={meeting.id} meeting={meeting} me={me} />
          ))
        )}
      </ul>
      <ScheduleMeetingSheet
        open={scheduleOpen}
        onClose={() => setScheduleOpen(false)}
        members={familyMembers}
        me={me}
        onSubmit={(body) => scheduleMeeting.mutate(body)}
        pending={scheduleMeeting.isPending}
      />
    </div>
  );
}
