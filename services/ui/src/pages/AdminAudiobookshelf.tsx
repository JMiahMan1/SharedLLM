import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { BookOpen, Link2, Loader2, RefreshCcw, UserPlus, AlertCircle, CheckCircle2, XCircle, MinusCircle, Power, KeyRound, Copy, Check } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../services/api';
import { errorText } from '../lib/errorText';
import AbsConnectionCard from '../components/admin/AbsConnectionCard';

type PersonRow = {
  username: string;
  state: 'linked' | 'not_linked' | 'refused';
  audiobookshelf_user: string | null;
  reason: string | null;
};

type AccountRow = {
  id?: string;
  username: string;
  type?: string;
  state: 'linked' | 'unowned';
  person: string | null;
  is_active: boolean;
  is_own?: boolean;
};

type AdminAnswer = {
  people: PersonRow[];
  accounts: AccountRow[];
};

type PlanRow = {
  username: string;
  action: 'create' | 'link' | 'none' | 'blocked';
  detail: string;
  reason?: string | null;
};

type PlanAnswer = { plan: PlanRow[]; changes_nothing: boolean; confirmed: boolean };

type ConfirmRow = { username: string; ok: boolean; action?: string; reason?: string | null; detail?: string };
type ConfirmAnswer = { confirmed: boolean; worked: string[]; failed: { username: string; reason: string }[]; results: ConfirmRow[] };

const STATE_LABEL: Record<string, string> = {
  linked: 'Linked',
  not_linked: 'Not linked',
  refused: 'Access refused',
  unowned: 'No person',
};

const STATE_TONE: Record<string, string> = {
  linked: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200',
  not_linked: 'border-amber-500/40 bg-amber-500/10 text-amber-200',
  refused: 'border-rose-500/40 bg-rose-500/10 text-rose-200',
  unowned: 'border-slate-500/40 bg-slate-500/10 text-slate-300',
};

function StateBadge({ state }: { state: string }) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2 py-1 text-xs font-medium ${STATE_TONE[state] || STATE_TONE.unowned}`}
      data-testid={`state-${state}`}
      style={{ minHeight: 24 }}
    >
      {state === 'linked' ? <CheckCircle2 size={12} aria-hidden="true" /> : null}
      {state === 'not_linked' ? <MinusCircle size={12} aria-hidden="true" /> : null}
      {state === 'refused' ? <XCircle size={12} aria-hidden="true" /> : null}
      {state === 'unowned' ? <AlertCircle size={12} aria-hidden="true" /> : null}
      <span>{STATE_LABEL[state] || state}</span>
    </span>
  );
}

function ActionPill({ action }: { action: string }) {
  const tone: Record<string, string> = {
    create: 'text-amber-200',
    link: 'text-sky-200',
    none: 'text-emerald-200',
    blocked: 'text-rose-200',
  };
  const label: Record<string, string> = {
    create: 'Will create',
    link: 'Will link',
    none: 'Nothing to do',
    blocked: 'Cannot set up',
  };
  return <span className={`text-sm font-medium ${tone[action] || 'text-slate-300'}`}>{label[action] || action}</span>;
}

export default function AdminAudiobookshelf() {
  const qc = useQueryClient();
  const [plan, setPlan] = useState<PlanAnswer | null>(null);
  const [confirmResult, setConfirmResult] = useState<ConfirmAnswer | null>(null);
  const [busyPerson, setBusyPerson] = useState<string | null>(null);
  const [busyAccountId, setBusyAccountId] = useState<string | null>(null);
  const [confirmOffAccountId, setConfirmOffAccountId] = useState<string | null>(null);
  const [confirmPasswordAccountId, setConfirmPasswordAccountId] = useState<string | null>(null);
  const [revealedPassword, setRevealedPassword] = useState<{ accountId: string; username: string; password: string } | null>(null);
  const [copied, setCopied] = useState(false);

  const query = useQuery({
    queryKey: ['abs-admin-accounts'],
    queryFn: () => api.absAdminAccounts(),
    refetchOnWindowFocus: false,
  });

  const planMutation = useMutation({
    mutationFn: (usernames?: string[]) => api.absAdminPlan(usernames),
    onSuccess: (data) => {
      setPlan(data);
      setConfirmResult(null);
    },
    onError: (err) => toast.error(errorText(err, 'Could not make the plan')),
  });

  const confirmMutation = useMutation({
    mutationFn: (usernames?: string[]) => api.absAdminConfirm(usernames),
    onSuccess: (data) => {
      setConfirmResult(data);
      setPlan(null);
      qc.invalidateQueries({ queryKey: ['abs-admin-accounts'] });
      if (data.failed.length === 0) {
        toast.success(data.worked.length ? `Set up ${data.worked.length} ${data.worked.length === 1 ? 'person' : 'people'}.` : 'Nothing needed doing.');
      } else if (data.worked.length > 0) {
        toast.error(`Set up ${data.worked.length}, but ${data.failed.length} did not work.`);
      } else {
        toast.error('None of them could be set up.');
      }
    },
    onError: (err) => toast.error(errorText(err, 'Could not set them up')),
  });

  const linkMutation = useMutation({
    mutationFn: (username: string) => api.issueAudiobookshelfTokens([username]),
    onMutate: (username) => setBusyPerson(username),
    onSuccess: (data, username) => {
      setBusyPerson(null);
      const issued = data.issued?.find((e) => e.username === username);
      const skipped = data.skipped?.find((e) => e.username === username);
      if (issued) {
        toast.success(`${username} is linked.`);
        qc.invalidateQueries({ queryKey: ['abs-admin-accounts'] });
        setConfirmResult(null);
      } else {
        toast.error(skipped?.reason || `Could not link ${username}.`);
      }
    },
    onError: (err) => {
      setBusyPerson(null);
      toast.error(errorText(err, 'Could not link this person'));
    },
  });

  const activeMutation = useMutation({
    mutationFn: ({ accountId, isActive }: { accountId: string; isActive: boolean }) => api.absAdminSetActive(accountId, isActive),
    onMutate: ({ accountId }) => setBusyAccountId(accountId),
    onSuccess: (_data, vars) => {
      setBusyAccountId(null);
      setConfirmOffAccountId(null);
      toast.success(vars.isActive ? 'Account turned on.' : 'Account turned off.');
      qc.invalidateQueries({ queryKey: ['abs-admin-accounts'] });
    },
    onError: (err) => {
      setBusyAccountId(null);
      toast.error(errorText(err, 'Could not change this account'));
    },
  });

  const passwordMutation = useMutation({
    mutationFn: ({ accountId, username }: { accountId: string; username: string }) => api.absAdminResetPassword(accountId),
    onMutate: ({ accountId }) => { setBusyAccountId(accountId); setCopied(false); },
    onSuccess: (data, vars) => {
      setBusyAccountId(null);
      setRevealedPassword({ accountId: vars.accountId, username: vars.username, password: data.password });
      toast.success('New password made. Copy it now. It will not be shown again.');
    },
    onError: (err) => {
      setBusyAccountId(null);
      toast.error(errorText(err, 'Could not make a new password'));
    },
  });

  const data = query.data as AdminAnswer | undefined;
  const people = data?.people || [];
  const accounts = data?.accounts || [];
  const needsSetup = people.filter((p) => p.state === 'not_linked' || p.state === 'refused');
  const planBusy = planMutation.isPending || confirmMutation.isPending;
  const confirmedMap = new Map((confirmResult?.results || []).map((r) => [r.username, r]));

  return (
    <div className="space-y-6" style={{ maxWidth: '100%' }}>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <BookOpen size={20} className="shrink-0 text-amber-300" aria-hidden="true" />
            <h1 className="text-xl font-semibold text-white" style={{ lineHeight: 1.3 }}>
              Audiobookshelf accounts
            </h1>
          </div>
          <p className="mt-2 text-sm text-slate-300" style={{ lineHeight: 1.5 }}>
            People of the household beside the accounts on the Audiobookshelf server. Passwords and tokens never show here.
          </p>
        </div>
        <button
          type="button"
          onClick={() => { setPlan(null); setConfirmResult(null); query.refetch(); }}
          className="inline-flex min-h-[44px] min-w-[44px] shrink-0 items-center justify-center gap-2 self-start rounded-lg border border-slate-600 bg-slate-800 px-4 py-2 text-sm font-medium text-slate-100 hover:bg-slate-700"
          aria-label="Refresh"
          data-testid="abs-refresh"
        >
          <RefreshCcw size={16} aria-hidden="true" />
          <span>Refresh</span>
        </button>
      </div>

      {query.isLoading ? (
        <div className="flex items-center gap-2 text-slate-300" role="status" aria-live="polite">
          <Loader2 size={18} className="animate-spin" aria-hidden="true" />
          <span>Loading accounts...</span>
        </div>
      ) : null}

      {query.isError ? (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-100" role="alert">
          <p className="font-medium">Could not load the accounts.</p>
          <p className="mt-1 break-words text-rose-200/90">{errorText(query.error, 'Try refreshing.')}</p>
        </div>
      ) : null}

      {data ? (
        <>
          <section className="rounded-2xl border border-slate-700/80 bg-slate-900/60 p-4 sm:p-5" aria-labelledby="abs-people-heading">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div className="min-w-0">
                <h2 id="abs-people-heading" className="text-base font-semibold text-white">People</h2>
                <p className="mt-1 text-sm text-slate-400">Each person and the account they use for audiobooks.</p>
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => planMutation.mutate(undefined)}
                  disabled={planBusy || people.length === 0}
                  className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg border border-amber-500/50 bg-amber-500/15 px-4 py-2 text-sm font-medium text-amber-100 hover:bg-amber-500/25 disabled:cursor-not-allowed disabled:opacity-50"
                  data-testid="abs-setup-all"
                >
                  {planMutation.isPending && !planMutation.variables ? <Loader2 size={16} className="animate-spin" aria-hidden="true" /> : <UserPlus size={16} aria-hidden="true" />}
                  <span>Set up everyone</span>
                </button>
              </div>
            </div>

            {confirmResult ? (
              <div className="mt-4 rounded-xl border border-slate-600 bg-slate-800/70 p-3 text-sm" aria-live="polite" data-testid="abs-confirm-result">
                <p className="font-medium text-white">Last set-up</p>
                <p className="mt-1 text-slate-300">
                  {confirmResult.worked.length > 0 ? `Worked: ${confirmResult.worked.join(', ')}.` : 'Nothing was changed.'}
                  {confirmResult.failed.length > 0 ? ` Did not work: ${confirmResult.failed.map((f) => f.username).join(', ')}.` : ''}
                </p>
              </div>
            ) : null}

            {plan ? (
              <div className="mt-4 rounded-xl border border-sky-500/40 bg-sky-500/10 p-4" data-testid="abs-plan">
                <p className="text-sm font-semibold text-white">This is what will happen. Nothing has changed yet.</p>
                <ul className="mt-3 space-y-2">
                  {plan.plan.map((row) => (
                    <li key={row.username} className="flex flex-col gap-1 rounded-lg bg-slate-900/40 px-3 py-2 sm:flex-row sm:items-center sm:justify-between">
                      <div className="min-w-0">
                        <span className="font-medium text-slate-100 break-words">{row.username}</span>
                        <span className="ml-2 text-slate-400 break-words">{row.detail}</span>
                      </div>
                      <ActionPill action={row.action} />
                    </li>
                  ))}
                </ul>
                <div className="mt-4 flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => confirmMutation.mutate(plan.plan.some((r) => r.action === 'create' || r.action === 'link') ? plan.plan.filter((r) => r.action === 'create' || r.action === 'link').map((r) => r.username) : undefined)}
                    disabled={confirmMutation.isPending || !plan.plan.some((r) => r.action === 'create' || r.action === 'link')}
                    className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-50"
                    data-testid="abs-confirm-setup"
                  >
                    {confirmMutation.isPending ? <Loader2 size={16} className="animate-spin" aria-hidden="true" /> : <CheckCircle2 size={16} aria-hidden="true" />}
                    <span>Confirm set-up</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setPlan(null)}
                    disabled={confirmMutation.isPending}
                    className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-slate-600 px-4 py-2 text-sm font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                    data-testid="abs-cancel-plan"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            ) : null}

            <div className="mt-4 space-y-3" data-testid="abs-people-list">
              {people.length === 0 ? (
                <p className="text-sm text-slate-400">No people found.</p>
              ) : null}
              {people.map((person) => {
                const result = confirmedMap.get(person.username);
                const rowBusy = busyPerson === person.username || (planBusy && planMutation.variables?.includes?.(person.username));
                const canLinkSameName = person.state === 'not_linked';
                return (
                  <div
                    key={person.username}
                    className="rounded-xl border border-slate-700/80 bg-slate-800/40 p-3"
                    data-testid={`person-row-${person.username}`}
                  >
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-white break-words">{person.username}</span>
                          <StateBadge state={person.state} />
                        </div>
                        <p className="mt-1 text-sm text-slate-400 break-words">
                          {person.state === 'linked' && person.audiobookshelf_user
                            ? `Uses the "${person.audiobookshelf_user}" account on the server.`
                            : person.state === 'refused'
                              ? (person.reason || 'Access is refused.')
                              : 'No Audiobookshelf account is linked to this person.'}
                        </p>
                        {result && !result.ok ? (
                          <p className="mt-2 text-sm text-rose-200 break-words" role="status">
                            Did not work: {result.reason || 'Something went wrong.'}
                          </p>
                        ) : null}
                        {result && result.ok ? (
                          <p className="mt-2 text-sm text-emerald-200" role="status">Worked.</p>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {canLinkSameName ? (
                          <button
                            type="button"
                            onClick={() => linkMutation.mutate(person.username)}
                            disabled={rowBusy || planBusy}
                            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-2 rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm font-medium text-slate-100 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
                            data-testid={`abs-link-${person.username}`}
                            aria-label={`Link ${person.username} to a same-name account`}
                          >
                            {busyPerson === person.username ? <Loader2 size={16} className="animate-spin" aria-hidden="true" /> : <Link2 size={16} aria-hidden="true" />}
                            <span>Link account</span>
                          </button>
                        ) : null}
                        {(person.state === 'not_linked' || person.state === 'refused') ? (
                          <button
                            type="button"
                            onClick={() => {
                              setConfirmResult(null);
                              planMutation.mutate([person.username]);
                            }}
                            disabled={planBusy}
                            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm font-medium text-amber-100 hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-50"
                            data-testid={`abs-setup-${person.username}`}
                          >
                            {planMutation.isPending && planMutation.variables?.[0] === person.username && planMutation.variables?.length === 1 ? <Loader2 size={16} className="animate-spin" aria-hidden="true" /> : <UserPlus size={16} aria-hidden="true" />}
                            <span>{result && !result.ok ? 'Try again' : 'Set up'}</span>
                          </button>
                        ) : null}
                        {person.state === 'linked' && result && !result.ok ? (
                          <button
                            type="button"
                            onClick={() => { setConfirmResult(null); planMutation.mutate([person.username]); }}
                            disabled={planBusy}
                            className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm font-medium text-amber-100 hover:bg-amber-500/20 disabled:opacity-50"
                            data-testid={`abs-retry-${person.username}`}
                          >
                            Try again
                          </button>
                        ) : null}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          <section className="rounded-2xl border border-slate-700/80 bg-slate-900/60 p-4 sm:p-5" aria-labelledby="abs-accounts-heading">
            <h2 id="abs-accounts-heading" className="text-base font-semibold text-white">Accounts on the server</h2>
            <p className="mt-1 text-sm text-slate-400">Every account the Audiobookshelf server knows about.</p>
            <div className="mt-4 space-y-3" data-testid="abs-accounts-list">
              {accounts.length === 0 ? (
                <p className="text-sm text-slate-400">No accounts found on the server.</p>
              ) : null}
              {accounts.map((account) => {
                const accountId = account.id || account.username;
                const isBusy = busyAccountId === accountId;
                const isRoot = (account.type || '').toLowerCase() === 'root';
                const isOwn = !!account.is_own;
                const protectedAccount = isRoot || isOwn;
                const protectedReason = isRoot
                  ? 'This is the server owner account. It cannot be changed here.'
                  : isOwn
                    ? 'This account is used by Jarvis and cannot be changed here.'
                    : null;
                const confirmOff = confirmOffAccountId === accountId;
                const confirmPassword = confirmPasswordAccountId === accountId;
                const showingPassword = revealedPassword?.accountId === accountId ? revealedPassword : null;
                const accountName = account.person || account.username;
                return (
                  <div key={accountId} className="rounded-xl border border-slate-700/80 bg-slate-800/40 p-3" data-testid={`account-row-${account.username}`}>
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-white break-words">{account.username}</span>
                          <StateBadge state={account.state} />
                          {!account.is_active ? (
                            <span className="inline-flex items-center rounded-full border border-rose-500/40 bg-rose-500/10 px-2 py-1 text-xs text-rose-200">Switched off</span>
                          ) : null}
                          {isRoot ? (
                            <span className="inline-flex items-center rounded-full border border-slate-500/40 bg-slate-500/10 px-2 py-1 text-xs text-slate-300">Server owner</span>
                          ) : null}
                          {isOwn ? (
                            <span className="inline-flex items-center rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-1 text-xs text-sky-200">Used by Jarvis</span>
                          ) : null}
                        </div>
                        <p className="mt-1 text-sm text-slate-400 break-words">
                          {account.person ? `Linked to ${account.person}.` : 'No person of the household is linked to this account.'}
                        </p>
                        {protectedReason ? (
                          <p className="mt-2 text-sm text-slate-300 break-words" data-testid={`abs-protected-${account.username}`}>
                            {protectedReason}
                          </p>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {account.is_active ? (
                          <button
                            type="button"
                            onClick={() => { setConfirmOffAccountId(accountId); setConfirmPasswordAccountId(null); setRevealedPassword(null); setCopied(false); }}
                            disabled={isBusy || protectedAccount}
                            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-sm font-medium text-rose-100 hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-50"
                            data-testid={`abs-turn-off-${account.username}`}
                            aria-label={`Turn off ${account.username}`}
                            title={protectedReason || 'Turn this account off'}
                          >
                            <Power size={16} aria-hidden="true" />
                            <span>Turn off</span>
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => activeMutation.mutate({ accountId, isActive: true })}
                            disabled={isBusy}
                            className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-sm font-medium text-emerald-100 hover:bg-emerald-500/20 disabled:cursor-not-allowed disabled:opacity-50"
                            data-testid={`abs-turn-on-${account.username}`}
                            aria-label={`Turn on ${account.username}`}
                          >
                            {isBusy && activeMutation.variables?.accountId === accountId ? <Loader2 size={16} className="animate-spin" aria-hidden="true" /> : <Power size={16} aria-hidden="true" />}
                            <span>Turn on</span>
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => { setConfirmOffAccountId(null); setConfirmPasswordAccountId(accountId); setRevealedPassword(null); setCopied(false); }}
                          disabled={isBusy || protectedAccount}
                          className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-2 rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm font-medium text-slate-100 hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
                          data-testid={`abs-reset-password-${account.username}`}
                          aria-label={`Make a new password for ${account.username}`}
                          title={protectedReason || 'Make a new password'}
                        >
                          {isBusy && passwordMutation.variables?.accountId === accountId ? <Loader2 size={16} className="animate-spin" aria-hidden="true" /> : <KeyRound size={16} aria-hidden="true" />}
                          <span>New password</span>
                        </button>
                      </div>
                    </div>

                    {confirmOff ? (
                      <div className="mt-3 rounded-xl border border-rose-500/40 bg-rose-500/10 p-3" data-testid={`abs-confirm-off-${account.username}`}>
                        <p className="text-sm font-medium text-rose-100">Turn off this account?</p>
                        <p className="mt-1 text-sm text-rose-100/90 break-words">
                          {account.person ? `${account.person} will not be able to listen until this account is turned on again.` : 'This person will not be able to listen until this account is turned on again.'}
                        </p>
                        <div className="mt-3 flex flex-wrap gap-2">
                          <button
                            type="button"
                            onClick={() => activeMutation.mutate({ accountId, isActive: false })}
                            disabled={isBusy}
                            className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg bg-rose-600 px-4 py-2 text-sm font-medium text-white hover:bg-rose-500 disabled:cursor-not-allowed disabled:opacity-50"
                            data-testid={`abs-confirm-off-submit-${account.username}`}
                          >
                            {isBusy ? <Loader2 size={16} className="animate-spin" aria-hidden="true" /> : null}
                            <span>Turn off account</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmOffAccountId(null)}
                            disabled={isBusy}
                            className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-slate-600 px-4 py-2 text-sm font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : null}

                    {confirmPassword ? (
                      <div className="mt-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3" data-testid={`abs-confirm-password-${account.username}`}>
                        <p className="text-sm font-medium text-amber-100">Make a new password?</p>
                        <p className="mt-1 text-sm text-amber-100/90 break-words">
                          {accountName} will be signed out of the Audiobookshelf app on every device and needs the new password there. Listening in Jarvis keeps working.
                        </p>
                        <div className="mt-3 flex flex-wrap gap-2">
                          <button
                            type="button"
                            onClick={() => { setConfirmPasswordAccountId(null); passwordMutation.mutate({ accountId, username: account.username }); }}
                            disabled={isBusy}
                            className="inline-flex min-h-[44px] items-center justify-center gap-2 rounded-lg bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-500 disabled:cursor-not-allowed disabled:opacity-50"
                            data-testid={`abs-confirm-password-submit-${account.username}`}
                          >
                            {isBusy ? <Loader2 size={16} className="animate-spin" aria-hidden="true" /> : <KeyRound size={16} aria-hidden="true" />}
                            <span>Make new password</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmPasswordAccountId(null)}
                            disabled={isBusy}
                            className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-slate-600 px-4 py-2 text-sm font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
                            data-testid={`abs-confirm-password-cancel-${account.username}`}
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : null}

                    {showingPassword ? (
                      <div className="mt-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-3" data-testid={`abs-password-reveal-${account.username}`}>
                        <p className="text-sm font-medium text-amber-100">New password (shown once)</p>
                        <p className="mt-1 text-sm text-amber-100/90 break-words">
                          Copy this now. It will not be shown again and is not saved in plain text. {accountName} will be signed out of the Audiobookshelf app on every device and needs the new password there. Listening in Jarvis keeps working.
                        </p>
                        <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
                          <code className="min-w-0 flex-1 rounded-lg bg-slate-950/70 px-3 py-3 text-sm text-white break-all select-all" data-testid={`abs-password-value-${account.username}`}>
                            {showingPassword.password}
                          </code>
                          <div className="flex flex-wrap gap-2">
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  await navigator.clipboard.writeText(showingPassword.password);
                                  setCopied(true);
                                  toast.success('Password copied.');
                                } catch {
                                  toast.error('Could not copy. You can still select the password.');
                                }
                              }}
                              className="inline-flex min-h-[44px] min-w-[44px] items-center justify-center gap-2 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-sm font-medium text-amber-100 hover:bg-amber-500/25"
                              data-testid={`abs-copy-password-${account.username}`}
                            >
                              {copied ? <Check size={16} aria-hidden="true" /> : <Copy size={16} aria-hidden="true" />}
                              <span>{copied ? 'Copied' : 'Copy'}</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => { setRevealedPassword(null); setCopied(false); }}
                              className="inline-flex min-h-[44px] items-center justify-center rounded-lg border border-slate-600 px-3 py-2 text-sm font-medium text-slate-200 hover:bg-slate-800"
                              data-testid={`abs-hide-password-${account.username}`}
                            >
                              Done
                            </button>
                          </div>
                        </div>
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </section>

          <AbsConnectionCard />

          {needsSetup.length > 0 ? (
            <p className="text-xs text-slate-500">
              {needsSetup.length} {needsSetup.length === 1 ? 'person needs' : 'people need'} set-up or attention.
            </p>
          ) : (
            <p className="text-xs text-slate-500">Everyone with an account is linked.</p>
          )}
        </>
      ) : null}
    </div>
  );
}
