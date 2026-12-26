import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Activity, AlertTriangle, CheckCircle2, ChevronDown, Clock, History, MessageSquare, PowerOff, Search, ShieldAlert, Square, Terminal, Trash2, Volume2, XCircle } from 'lucide-react';
import toast from 'react-hot-toast';
import { api, type RavenConfig, type RavenMission } from '../../services/api';
import type { AdminFixPlan } from '../../types/api';
import { errorText } from '../../lib/errorText';
import HelpTooltip from '../ui/HelpTooltip';
import RavenAuditLog from './RavenAuditLog';
import RavenLiveTrace from './RavenLiveTrace';
import RavenMissionDetail from './RavenMissionDetail';
import { confirmDialog } from '../ui/confirmDialog';
import { MISSION_ACTIVE } from '../../lib/missionLog';

const SCAN_INTERVALS: [number, string][] = [
  [60, 'Every minute'],
  [300, 'Every 5 minutes'],
  [3600, 'Hourly'],
  [86400, 'Daily'],
];

const btn = 'glass-button min-h-11 px-4 flex items-center justify-center gap-2 text-xs font-black uppercase tracking-widest disabled:opacity-50';

const formatDuration = (secs?: number | null) => (secs == null ? '' : `${Math.floor(secs / 60)}m ${secs % 60}s`);

/**
 * Raven's background health watch (the gateway's Raven worker scans container
 * logs and files `admin_fix` missions for an admin to approve) and the
 * missions it and the family have started.
 */
export default function RavenOpsPanel() {
  const queryClient = useQueryClient();
  const [draftConfig, setDraftConfig] = useState<Partial<RavenConfig>>({});
  const [isAuditLogOpen, setIsAuditLogOpen] = useState(false);
  const [liveMissionId, setLiveMissionId] = useState<number | null>(null);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [selectedPlanId, setSelectedPlanId] = useState<string | null>(null);
  const [planDiscussion, setPlanDiscussion] = useState('');
  const [planEditBrief, setPlanEditBrief] = useState<string | null>(null);
  // A notice about a mission (it needs approval, it finished) opens it here:
  // /admin/ops?mission=<id>. The parameter is then dropped, so closing the
  // detail and going back does not open it again.
  const [searchParams, setSearchParams] = useSearchParams();
  const linkedMission = searchParams.get('mission');
  useEffect(() => {
    if (!linkedMission) return;
    const id = Number(linkedMission);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- following the link
    if (Number.isInteger(id) && id > 0) setDetailId(id);
    setSearchParams((params) => {
      params.delete('mission');
      return params;
    }, { replace: true });
  }, [linkedMission, setSearchParams]);
  const [missionPrompt, setMissionPrompt] = useState('');
  // The Recent list caps itself at 15; "show all" lifts that cap on purpose.
  const [showAllHistory, setShowAllHistory] = useState(false);

  const { data: config, isLoading: configLoading, isError: configError } = useQuery<RavenConfig>({
    queryKey: ['raven-config'],
    queryFn: () => api.getRavenConfig(),
  });

  const { data: missions = [], isLoading: missionsLoading } = useQuery<RavenMission[]>({
    queryKey: ['raven-missions-admin'],
    queryFn: () => api.getAdminRavenQueue(),
    refetchInterval: 5000,
  });

  const { data: fixPlans = [], isLoading: plansLoading } = useQuery<AdminFixPlan[]>({
    queryKey: ['admin-fix-plans'],
    queryFn: () => api.listAdminFixPlans(),
    refetchInterval: 5000,
  });

  const { data: voicesRes } = useQuery({ queryKey: ['raven-voices'], queryFn: () => api.getRavenVoices() });
  const voices = voicesRes?.voices || [];
  const featured = voicesRes?.featured || [];

  const refreshMissions = () => queryClient.invalidateQueries({ queryKey: ['raven-missions-admin'] });
  const refreshPlans = () => queryClient.invalidateQueries({ queryKey: ['admin-fix-plans'] });

  const updateConfigMutation = useMutation({
    mutationFn: (newConfig: Partial<RavenConfig>) => api.updateRavenConfig(newConfig),
    onSuccess: (_result, saved) => {
      queryClient.invalidateQueries({ queryKey: ['raven-config'] });
      // Drop only what was saved: clearing every draft threw away a number
      // typed in one box when another setting was saved or toggled.
      setDraftConfig((draft) => {
        const next = { ...draft };
        for (const key of Object.keys(saved) as Array<keyof RavenConfig>) {
          if (next[key] === saved[key]) delete next[key];
        }
        return next;
      });
      toast.success('Raven settings saved');
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to save Raven settings')),
  });

  // Plan-first: "Start a mission" creates a fix plan (analysis only). No work starts.
  const startMissionMutation = useMutation({
    mutationFn: (vars: { query: string; workspaceId?: string | null }) => api.createAdminFixPlan(vars.query),
    onSuccess: (data) => {
      refreshPlans();
      toast.success(`Fix plan created (${data.plan?.id || 'plan'}). Review and confirm before work starts.`);
      setMissionPrompt('');
      if (data.plan?.id) setSelectedPlanId(data.plan.id);
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Could not create the fix plan')),
  });

  // Plan-first: "Run fix" creates a plan for the proposed mission. No dispatch.
  const executeMissionMutation = useMutation({
    mutationFn: (id: number) => api.createAdminFixPlanFromMission(id),
    onSuccess: (data) => {
      refreshPlans();
      toast.success(data?.deduped ? 'Fix plan already exists. Confirm it to start work.' : 'Fix plan created. Review and confirm before work starts.');
      if (data?.plan?.id) setSelectedPlanId(data.plan.id);
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to create fix plan')),
  });

  const confirmPlanMutation = useMutation({
    mutationFn: (planId: string) => api.confirmAdminFixPlan(planId),
    onSuccess: (data) => {
      refreshPlans();
      refreshMissions();
      const missionId = data?.mission?.id ?? data?.result?.mission_id ?? data?.plan?.execution?.mission_id;
      if (data?.status === 'already_started') {
        // Another confirm (or the phone approve button) already dispatched it.
        toast.success(missionId ? `This plan was already started. Mission #${missionId}.` : 'This plan was already started.');
      } else {
        toast.success(missionId ? `Plan confirmed. Mission #${missionId} started.` : 'Plan confirmed and work started.');
      }
      if (missionId) setLiveMissionId(Number(missionId));
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to confirm/start the plan')),
  });

  const cancelPlanMutation = useMutation({
    mutationFn: (planId: string) => api.cancelAdminFixPlan(planId),
    onSuccess: () => {
      refreshPlans();
      toast.success('Plan cancelled');
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to cancel plan')),
  });

  const discussPlanMutation = useMutation({
    mutationFn: (vars: { planId: string; content: string }) => api.discussAdminFixPlan(vars.planId, vars.content, 'comment'),
    onSuccess: () => {
      refreshPlans();
      setPlanDiscussion('');
      toast.success('Comment added');
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to add comment')),
  });

  const revisePlanMutation = useMutation({
    mutationFn: (vars: { planId: string; brief: string }) => api.reviseAdminFixPlan(vars.planId, { brief: vars.brief }),
    onSuccess: () => {
      refreshPlans();
      setPlanEditBrief(null);
      toast.success('Plan revised (still waiting for confirmation)');
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to revise plan')),
  });

  const deleteMissionMutation = useMutation({
    mutationFn: (id: number) => api.deleteRavenMission(id),
    onSuccess: () => {
      refreshMissions();
      toast.success('Dismissed');
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to dismiss')),
  });

  const killMissionMutation = useMutation({
    mutationFn: (id: number) => api.killRavenMission(id),
    onSuccess: () => {
      refreshMissions();
      toast.success('Stop requested');
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to stop mission')),
  });

  const downloadModelsMutation = useMutation({
    mutationFn: () => api.downloadRavenModels(),
    onSuccess: (data) => {
      toast.success(`Voice models: ${(data.results ?? []).join(', ') || 'requested'}`);
      queryClient.invalidateQueries({ queryKey: ['raven-voices'] });
    },
    onError: (err: unknown) => toast.error(errorText(err, 'Failed to download voice models')),
  });

  if (configLoading) {
    return <div className="text-slate-400 animate-pulse text-sm">Loading Raven settings...</div>;
  }
  if (configError || !config) {
    return <div className="text-red-400 text-sm">Raven settings could not be loaded.</div>;
  }

  const current = { ...config, ...draftConfig };
  const triage = missions.filter((m) => m.mission_type === 'admin_fix' && m.status === 'pending');
  const active = missions.filter((m) => MISSION_ACTIVE.includes(m.status));
  const finished = missions.filter((m) => m.status === 'completed' || m.status === 'failed');
  const history = finished.slice(0, showAllHistory ? undefined : 15);
  const scanOptions = SCAN_INTERVALS.some(([v]) => v === current.raven_scan_interval)
    ? SCAN_INTERVALS
    : [...SCAN_INTERVALS, [current.raven_scan_interval, `Every ${current.raven_scan_interval}s`] as [number, string]];

  return (
    <div className="space-y-8">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-3 text-xl font-bold text-white">
            <ShieldAlert size={20} className="text-red-400" />
            Raven Mission Control
          </h3>
          <p className="mt-1 text-sm text-slate-400">
            Raven scans the containers&rsquo; logs and proposes a fix when a service keeps erroring. Nothing runs until you approve it here.
          </p>
        </div>
        <div className="flex items-center gap-4">
          <button onClick={() => setIsAuditLogOpen(true)} className={`${btn} text-slate-300`}>
            <History size={14} /> Audit log
          </button>
          <HelpTooltip docName="RAVEN_LEARNING_MEMORY.md" sectionTitle="Mission flow" label="Raven Mission Control" />
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <SettingCard icon={<PowerOff size={12} />} title="Health watch" hint="Pause or resume the background log scan.">
          <button
            onClick={() => updateConfigMutation.mutate({ raven_suspended: !current.raven_suspended })}
            disabled={updateConfigMutation.isPending}
            aria-pressed={!current.raven_suspended}
            className={`w-full min-h-11 rounded-xl text-xs font-black uppercase tracking-widest transition ${
              current.raven_suspended
                ? 'bg-red-500/20 text-red-300 border border-red-500/30 hover:bg-red-500/30'
                : 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30 hover:bg-emerald-500/30'
            }`}
          >
            {current.raven_suspended ? 'Paused: tap to resume' : 'Watching: tap to pause'}
          </button>
        </SettingCard>

        <SettingCard icon={<Clock size={12} />} title="Scan frequency" hint="How often Raven reads the logs.">
          <select
            value={current.raven_scan_interval}
            aria-label="Scan frequency"
            onChange={(e) => updateConfigMutation.mutate({ raven_scan_interval: parseInt(e.target.value, 10) })}
            disabled={updateConfigMutation.isPending}
            className="glass-input w-full min-h-11 bg-black/30 text-base"
          >
            {scanOptions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </SettingCard>

        <SettingCard icon={<AlertTriangle size={12} />} title="Error threshold" hint="Errors in one container's last 100 log lines before Raven proposes a fix.">
          <NumberSetting
            label="Error threshold"
            min={1}
            value={current.raven_error_threshold}
            onChange={(v) => setDraftConfig({ ...draftConfig, raven_error_threshold: v })}
            onSave={() => updateConfigMutation.mutate({ raven_error_threshold: current.raven_error_threshold })}
            dirty={draftConfig.raven_error_threshold != null && draftConfig.raven_error_threshold >= 1}
            busy={updateConfigMutation.isPending}
          />
        </SettingCard>

        <SettingCard icon={<Clock size={12} />} title="Mission time limit" hint="Longest a mission may run, in seconds. 0 means no limit.">
          <NumberSetting
            label="Mission time limit"
            min={0}
            step={60}
            value={current.raven_max_total_seconds ?? 0}
            onChange={(v) => setDraftConfig({ ...draftConfig, raven_max_total_seconds: v })}
            onSave={() => updateConfigMutation.mutate({ raven_max_total_seconds: current.raven_max_total_seconds })}
            dirty={draftConfig.raven_max_total_seconds != null && draftConfig.raven_max_total_seconds >= 0}
            busy={updateConfigMutation.isPending}
          />
        </SettingCard>
      </div>

      <div className="glass-card p-4 border border-white/10 space-y-3">
        <p className="text-xs font-black uppercase tracking-widest text-slate-500 flex items-center gap-2">
          <Volume2 size={12} /> Spoken replies (local text-to-speech)
        </p>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] sm:items-end">
          <div>
            <span className="text-xs text-slate-500 uppercase font-black mb-1 block">Engine</span>
            <div className="min-h-11 flex items-center text-sm text-white font-mono bg-black/20 px-3 rounded-lg border border-white/5 min-w-0 break-words [overflow-wrap:anywhere]">
              {current.system_default_tts_engine}
            </div>
          </div>
          <label className="block">
            <span className="text-xs text-slate-500 uppercase font-black mb-1 block">Voice</span>
            <select
              value={current.system_default_tts_voice}
              onChange={(e) => updateConfigMutation.mutate({ system_default_tts_voice: e.target.value })}
              disabled={!voices.length || updateConfigMutation.isPending}
              className="glass-input w-full min-h-11 bg-black/30 text-base"
            >
              {!voices.includes(current.system_default_tts_voice)
                && !featured.some((f) => f.id === current.system_default_tts_voice) && (
                <option value={current.system_default_tts_voice}>{current.system_default_tts_voice}</option>
              )}
              {featured.length > 0 && (
                <optgroup label="Featured">
                  {featured.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
                </optgroup>
              )}
              <optgroup label="All voices">
                {voices.filter((v) => !featured.some((f) => f.id === v)).map((v) => <option key={v} value={v}>{v}</option>)}
              </optgroup>
            </select>
          </label>
          <button
            onClick={() => downloadModelsMutation.mutate()}
            disabled={downloadModelsMutation.isPending}
            className={`${btn} text-blue-300`}
          >
            {downloadModelsMutation.isPending ? 'Downloading...' : 'Download voice models'}
          </button>
        </div>
        {!voices.length && (
          <p className="text-xs text-slate-500">No voices installed yet. Download the voice models (about 320 MB) to choose one.</p>
        )}
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
          <label className="block min-w-0">
            <span className="text-xs text-slate-500 uppercase font-black mb-1 block">Speech server</span>
            <input
              type="url"
              inputMode="url"
              value={current.speech_server_url ?? ''}
              onChange={(e) => setDraftConfig({ ...draftConfig, speech_server_url: e.target.value })}
              placeholder="http://host:port"
              data-testid="speech-server-url"
              className="glass-input w-full min-h-11 bg-black/30 text-base font-mono"
            />
          </label>
          <button
            onClick={() => updateConfigMutation.mutate({ speech_server_url: (current.speech_server_url ?? '').trim() })}
            disabled={draftConfig.speech_server_url == null || updateConfigMutation.isPending}
            data-testid="speech-server-save"
            className={`${btn} text-blue-300`}
          >
            Save
          </button>
        </div>
        <p className="text-xs text-slate-500">
          alpaca's audio server on the graphics card speaks every voice, Kokoro and Piper. Leave it empty to speak on this server.
        </p>
      </div>

      <section className="pt-6 border-t border-white/10">
        <h4 className="flex items-center gap-2 text-sm font-bold text-slate-300 mb-4 uppercase tracking-widest">
          <MessageSquare size={16} className="text-amber-400" /> Fix plan queue
        </h4>
        <p className="text-xs text-slate-500 mb-3">
          Plans are analysis only. Nothing runs until an admin confirms a plan.
        </p>
        {plansLoading ? (
          <p className="text-slate-500 text-sm">Loading plans...</p>
        ) : fixPlans.length === 0 ? (
          <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-6 text-center text-sm text-slate-500">No fix plans yet.</p>
        ) : (
          <div className="space-y-3">
            {fixPlans.map((plan) => {
              const selected = selectedPlanId === plan.id;
              const status = String(plan.status || '');
              const canConfirm = ['draft', 'discussing', 'awaiting_confirmation'].includes(status);
              const canCancel = !['cancelled', 'done', 'failed'].includes(status);
              const canDiscuss = ['draft', 'discussing', 'awaiting_confirmation'].includes(status);
              const sourceMissionId = plan.source?.mission_id;
              return (
                <div key={plan.id} className="glass-card p-4 border-l-4 border-l-amber-500/50 min-w-0">
                  <button onClick={() => setSelectedPlanId(selected ? null : plan.id)} className="w-full text-left min-h-11">
                    <div className="flex flex-wrap items-center gap-2 mb-1">
                      <span className={`px-2 py-0.5 rounded text-xs font-black uppercase tracking-widest ${planStatusTone(status)}`}>{status.replace(/_/g, ' ')}</span>
                      <span className="text-xs text-slate-500 font-mono">{plan.id}</span>
                      {sourceMissionId ? <span className="text-xs text-slate-500">mission #{sourceMissionId}</span> : null}
                    </div>
                    <p className="text-sm font-bold text-white min-w-0 break-words [overflow-wrap:anywhere]">{plan.title || 'Fix plan'}</p>
                    <p className="text-xs text-slate-400 break-words [overflow-wrap:anywhere]">{plan.brief}</p>
                    <p className="text-xs text-slate-500 mt-1">
                      Created {new Date((plan.created_at || 0) * 1000).toLocaleString()} by {plan.created_by || 'admin'}
                      {plan.confirmed_by ? ` - Confirmed by ${plan.confirmed_by}` : ''}
                    </p>
                  </button>

                  {selected && (
                    <div className="mt-4 space-y-4 border-t border-white/10 pt-4">
                      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                        <PlanField label="Problem / goals" value={plan.plan?.problem_goals} />
                        <PlanField label="Proposed approach" value={plan.plan?.proposed_approach} />
                        <PlanField label="Likely files / services" value={plan.plan?.likely_files_services} />
                        <PlanField label="Risks" value={plan.plan?.risks} />
                        <PlanField label="Test plan" value={plan.plan?.test_plan} />
                        <PlanField label="Rollback plan" value={plan.plan?.rollback_plan} />
                        <PlanField label="Open questions" value={plan.plan?.open_questions} />
                      </div>

                      <div>
                        <p className="text-xs font-black uppercase tracking-widest text-slate-500 mb-2">Discussion</p>
                        {(plan.discussion || []).length === 0 ? (
                          <p className="text-xs text-slate-500">No discussion yet.</p>
                        ) : (
                          <div className="space-y-2 max-h-48 overflow-y-auto pr-1">
                            {(plan.discussion || []).map((m) => (
                              <div key={m.id} className="rounded-lg bg-black/20 border border-white/5 px-3 py-2">
                                <p className="text-xs text-slate-500">{m.author} - {m.kind} - {new Date((m.created_at || 0) * 1000).toLocaleString()}</p>
                                <p className="text-xs text-slate-200 whitespace-pre-wrap break-words">{m.content}</p>
                              </div>
                            ))}
                          </div>
                        )}
                        {canDiscuss && (
                          <div className="mt-2 flex flex-col gap-2">
                            <textarea
                              value={planDiscussion}
                              onChange={(e) => setPlanDiscussion(e.target.value)}
                              placeholder="Ask a question or add context..."
                              aria-label="Plan discussion"
                              rows={2}
                              className="glass-input w-full text-base resize-y"
                            />
                            <div className="flex flex-wrap gap-2">
                              <button
                                onClick={() => discussPlanMutation.mutate({ planId: plan.id, content: planDiscussion.trim() })}
                                disabled={!planDiscussion.trim() || discussPlanMutation.isPending}
                                className={`${btn} text-slate-200`}
                              >
                                <MessageSquare size={12} /> Add comment
                              </button>
                            </div>
                          </div>
                        )}
                      </div>

                      <div>
                        <p className="text-xs font-black uppercase tracking-widest text-slate-500 mb-2">Revise brief</p>
                        <textarea
                          value={planEditBrief ?? plan.brief}
                          onChange={(e) => setPlanEditBrief(e.target.value)}
                          aria-label="Revise plan brief"
                          rows={3}
                          disabled={!canDiscuss}
                          className="glass-input w-full text-base resize-y"
                        />
                        {canDiscuss && (
                          <button
                            onClick={() => revisePlanMutation.mutate({ planId: plan.id, brief: (planEditBrief ?? plan.brief).trim() })}
                            disabled={!(planEditBrief ?? plan.brief).trim() || revisePlanMutation.isPending}
                            className={`${btn} mt-2 text-blue-300`}
                          >
                            Save revision
                          </button>
                        )}
                      </div>

                      <div className="flex flex-wrap gap-2">
                        {canConfirm && (
                          <button
                            onClick={async () => {
                              if (await confirmDialog({ title: 'Confirm this fix plan?', body: `Confirm plan ${plan.id}? Work will start only after this confirmation.`, confirmLabel: 'Confirm and start', danger: false })) {
                                confirmPlanMutation.mutate(plan.id);
                              }
                            }}
                            disabled={confirmPlanMutation.isPending && confirmPlanMutation.variables === plan.id}
                            className={`${btn} text-emerald-300`}
                          >
                            <CheckCircle2 size={12} /> Confirm and start
                          </button>
                        )}
                        {canCancel && (
                          <button
                            onClick={async () => {
                              // Accurate copy: for plans whose mission was already
                              // dispatched, cancelling stops that mission too; for
                              // unstarted plans nothing has run yet. Match the
                              // backend cancel semantics: a claim in flight
                              // (execution.state 'dispatching') counts as
                              // dispatched even before a mission_id exists.
                              const missionId = plan.execution?.mission_id;
                              const execState = String(plan.execution?.state || '');
                              const dispatched =
                                ['approved', 'queued', 'running'].includes(status) ||
                                ['dispatching', 'queued', 'running'].includes(execState);
                              const body = dispatched
                                ? missionId
                                  ? `Cancel plan ${plan.id}? This will also stop mission #${missionId} if it is still running.`
                                  : `Cancel plan ${plan.id}? Work may already be starting; cancelling will stop it.`
                                : `Cancel plan ${plan.id}? No work has been started from it.`;
                              if (await confirmDialog({ title: 'Cancel this plan?', body, confirmLabel: 'Cancel plan', danger: true })) {
                                cancelPlanMutation.mutate(plan.id);
                              }
                            }}
                            disabled={cancelPlanMutation.isPending && cancelPlanMutation.variables === plan.id}
                            className={`${btn} text-red-300`}
                          >
                            <XCircle size={12} /> Cancel plan
                          </button>
                        )}
                        {plan.execution?.mission_id ? (
                          <button onClick={() => setLiveMissionId(Number(plan.execution?.mission_id))} className={`${btn} text-blue-300`}>
                            <Terminal size={12} /> Watch mission
                          </button>
                        ) : null}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      <MissionSection icon={<Activity size={16} className="text-orange-400" />} title="Proposed fixes" loading={missionsLoading}
        empty="No proposed fixes. Raven has not seen a container keep failing.">
        {triage.map((mission) => (
          <div key={mission.id} data-focus-id={`mission-${mission.id}`} className="glass-card p-4 border-l-4 border-l-orange-500/50 flex flex-col gap-3 min-w-0">
            <div className="min-w-0">
              <p className="text-sm font-bold text-white min-w-0 break-words [overflow-wrap:anywhere]">{mission.target_container || 'System'}</p>
              <p className="text-xs text-slate-400 break-words [overflow-wrap:anywhere]">{mission.error_summary}</p>
              <p className="text-xs text-slate-500 mt-1">Found {new Date(mission.queued_at ?? mission.created_at).toLocaleString()}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                onClick={() => executeMissionMutation.mutate(mission.id)}
                disabled={executeMissionMutation.isPending && executeMissionMutation.variables === mission.id}
                className={`${btn} text-amber-300`}
              >
                <Search size={12} /> Plan fix
              </button>
              <button onClick={() => setDetailId(mission.id)} className={`${btn} text-slate-300`}>
                <Terminal size={12} /> Details
              </button>
              <button
                onClick={async () => {
                  if (await confirmDialog({ title: 'Dismiss this mission?', body: `Dismiss mission #${mission.id}? Its queued job is cleaned up.`, confirmLabel: 'Dismiss', danger: true })) deleteMissionMutation.mutate(mission.id);
                }}
                disabled={deleteMissionMutation.isPending}
                className={`${btn} text-slate-400`}
              >
                <Trash2 size={12} /> Dismiss
              </button>
            </div>
          </div>
        ))}
      </MissionSection>

      <MissionSection icon={<Activity size={16} className="text-emerald-400" />} title="Running now" loading={missionsLoading}
        empty="No missions are running.">
        {active.map((mission) => (
          <div key={mission.id} data-focus-id={`mission-${mission.id}`} className="glass-card p-4 border-l-4 border-l-emerald-500/50 flex flex-col gap-3 min-w-0">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2 mb-1">
                <span className="bg-emerald-500/10 text-emerald-300 px-2 py-0.5 rounded text-xs font-black uppercase tracking-widest">{mission.status}</span>
                <span className="text-xs text-slate-400">#{mission.id} | {mission.mission_type}</span>
              </div>
              <p className="text-xs text-slate-300 break-words [overflow-wrap:anywhere]">{mission.proposed_mission}</p>
              <div className="w-full bg-black/40 rounded-full h-1.5 mt-2 overflow-hidden">
                <div className="bg-emerald-500 h-1.5 rounded-full transition-all duration-500" style={{ width: `${mission.progress || 0}%` }} />
              </div>
              <p className="text-xs text-slate-500 mt-1">
                {mission.started_at
                  ? `Started ${new Date(mission.started_at).toLocaleString()}`
                  : `Queued ${new Date(mission.queued_at ?? mission.created_at).toLocaleString()}`}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <button onClick={() => setLiveMissionId(mission.id)} className={`${btn} text-blue-300`}>
                <Terminal size={12} /> Watch
              </button>
              <button
                onClick={async () => {
                  if (await confirmDialog({ title: 'Stop this mission?', body: `Stop mission #${mission.id}?`, confirmLabel: 'Stop', danger: true })) killMissionMutation.mutate(mission.id);
                }}
                disabled={killMissionMutation.isPending}
                className={`${btn} text-red-400`}
              >
                <Square size={12} /> Stop
              </button>
            </div>
          </div>
        ))}
      </MissionSection>

      <MissionSection icon={<Clock size={16} className="text-blue-400" />} title="Recent missions" loading={missionsLoading}
        empty="No finished missions yet.">
        {finished.length > 15 && (
          <button
            onClick={() => setShowAllHistory((v) => !v)}
            className={`${btn} text-slate-300 mb-3`}
          >
            <ChevronDown size={12} /> {showAllHistory ? 'Show fewer' : `Show all (${finished.length})`}
          </button>
        )}
        {history.map((mission) => (
          <button
            key={mission.id}
            onClick={() => setDetailId(mission.id)}
            className={`w-full text-left glass-card p-4 min-h-11 border-l-4 hover:bg-white/5 transition min-w-0 ${
              mission.status === 'completed' ? 'border-l-emerald-500/40' : 'border-l-red-500/40'
            }`}
          >
            <div className="flex flex-wrap items-center gap-2 mb-1">
              <span className={`px-2 py-0.5 rounded text-xs font-black uppercase tracking-widest ${
                mission.status === 'completed' ? 'bg-emerald-500/10 text-emerald-300' : 'bg-red-500/10 text-red-300'
              }`}>
                {mission.status}
              </span>
              <span className="text-xs text-slate-500 font-mono">#{mission.id}</span>
              <span className="text-xs text-slate-400 min-w-0 break-words [overflow-wrap:anywhere]">{mission.target_container || mission.mission_type}</span>
            </div>
            <p className="text-xs text-slate-400 break-words [overflow-wrap:anywhere]">{mission.proposed_mission}</p>
            <p className="text-xs text-slate-500 mt-1">
              {mission.completed_at ? new Date(mission.completed_at).toLocaleString() : ''}
              {mission.duration != null ? ` | ${formatDuration(mission.duration)}` : ''}
            </p>
          </button>
        ))}
      </MissionSection>

      <section className="pt-6 border-t border-white/10">
        <h4 className="flex items-center gap-2 text-sm font-bold text-slate-300 mb-2 uppercase tracking-widest">
          <Search size={16} className="text-emerald-400" />
          Start a fix (plan first)
        </h4>
        <p className="text-xs text-slate-500 mb-3">
          Creates a plan for review. No changes run and no job is started until an admin confirms the plan.
          To steer a finished mission, open it under Recent missions and send follow-up instructions.
        </p>
        <textarea
          value={missionPrompt}
          onChange={(e) => setMissionPrompt(e.target.value)}
          placeholder="What should Raven investigate or fix?"
          aria-label="Mission brief"
          rows={3}
          disabled={startMissionMutation.isPending}
          className="glass-input w-full text-base resize-y"
        />
        <button
          onClick={() => startMissionMutation.mutate({ query: missionPrompt.trim() })}
          disabled={!missionPrompt.trim() || startMissionMutation.isPending}
          className={`${btn} mt-2 w-full sm:w-auto text-emerald-300`}
        >
          <Search size={12} />
          {startMissionMutation.isPending ? 'Creating plan...' : 'Create fix plan'}
        </button>
      </section>

      <RavenAuditLog isOpen={isAuditLogOpen} onClose={() => setIsAuditLogOpen(false)} />
      <RavenLiveTrace isOpen={liveMissionId !== null} onClose={() => setLiveMissionId(null)} missionId={liveMissionId} />
      <RavenMissionDetail
        missionId={detailId}
        onClose={() => setDetailId(null)}
        onRefined={(id) => {
          refreshMissions();
          setLiveMissionId(id);
        }}
      />
    </div>
  );
}

function SettingCard({ icon, title, hint, children }: { icon: React.ReactNode; title: string; hint: string; children: React.ReactNode }) {
  return (
    <div className="glass-card p-4 border border-white/10 flex flex-col justify-between gap-3 min-w-0">
      <div>
        <p className="text-xs font-black uppercase tracking-widest text-slate-500 mb-1 flex items-center gap-2">{icon} {title}</p>
        <p className="text-sm text-slate-300">{hint}</p>
      </div>
      {children}
    </div>
  );
}

interface NumberSettingProps {
  label: string;
  value: number;
  min: number;
  step?: number;
  dirty: boolean;
  busy: boolean;
  onChange: (v: number) => void;
  onSave: () => void;
}

function NumberSetting({ label, value, min, step, dirty, busy, onChange, onSave }: NumberSettingProps) {
  return (
    <div className="flex gap-2">
      <input
        type="number"
        inputMode="numeric"
        aria-label={label}
        min={min}
        step={step}
        value={Number.isNaN(value) ? '' : value}
        onChange={(e) => onChange(parseInt(e.target.value, 10))}
        className="glass-input flex-1 min-w-0 min-h-11 text-base"
      />
      <button onClick={onSave} disabled={busy || !dirty} className={`${btn} text-slate-200`}>
        Save
      </button>
    </div>
  );
}

function planStatusTone(status: string): string {
  switch (status) {
    case 'awaiting_confirmation':
    case 'discussing':
    case 'draft':
      return 'bg-amber-500/10 text-amber-300';
    case 'approved':
    case 'queued':
    case 'running':
      return 'bg-blue-500/10 text-blue-300';
    case 'done':
      return 'bg-emerald-500/10 text-emerald-300';
    case 'failed':
    case 'cancelled':
      return 'bg-red-500/10 text-red-300';
    default:
      return 'bg-slate-500/10 text-slate-300';
  }
}

function PlanField({ label, value }: { label: string; value: unknown }) {
  const items = Array.isArray(value) ? value.map((v) => String(v)).filter(Boolean) : null;
  const text = !Array.isArray(value) && value != null ? String(value) : '';
  return (
    <div className="rounded-xl border border-white/5 bg-black/20 p-3 min-w-0">
      <p className="text-xs font-black uppercase tracking-widest text-slate-500 mb-1">{label}</p>
      {items ? (
        items.length ? (
          <ul className="list-disc pl-4 space-y-1 text-xs text-slate-200">
            {items.map((item, i) => <li key={i} className="break-words">{item}</li>)}
          </ul>
        ) : <p className="text-xs text-slate-500">None</p>
      ) : (
        <p className="text-xs text-slate-200 whitespace-pre-wrap break-words">{text || 'None'}</p>
      )}
    </div>
  );
}

function MissionSection({ icon, title, loading, empty, children }: {
  icon: React.ReactNode; title: string; loading: boolean; empty: string; children: React.ReactNode[];
}) {
  return (
    <section className="pt-6 border-t border-white/10">
      <h4 className="flex items-center gap-2 text-sm font-bold text-slate-300 mb-4 uppercase tracking-widest">{icon}{title}</h4>
      {loading ? (
        <p className="text-slate-500 text-sm">Loading...</p>
      ) : children.length === 0 ? (
        <p className="rounded-2xl border border-white/5 bg-white/5 px-4 py-6 text-center text-sm text-slate-500">{empty}</p>
      ) : (
        <div className="space-y-3">{children}</div>
      )}
    </section>
  );
}
