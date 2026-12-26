import { Fragment, lazy, Suspense, useState, type ReactNode } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { isAxiosError } from 'axios';
import { ExternalLink, Gamepad2, Hammer, Image as ImageIcon, Music, Play, Presentation, Square, Sparkles, Stethoscope, Wand2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { errorText } from '../../lib/errorText';
import {
  previewState,
  runSummary,
  stackLine,
  stepsFor,
  stlEditLine,
  stlSizeLine,
  stlVerdict,
  verifyLine,
  type StlEdit,
  type StlSummary,
  type StudioVerdict,
} from '../../lib/studio';
import { api } from '../../services/api';
import type { StudioPart } from '../../lib/workspaceModes';
import type { Workspace } from '../../services/api';
import WorkspaceCuratorPanel from './WorkspaceCuratorPanel';
import { confirmDialog } from '../ui/confirmDialog';

const MusicStudio = lazy(() => import('./music/MusicStudio'));

/** The server refused because the file already exists (it never overwrites unasked). */
function isConflict(error: unknown): boolean {
  return isAxiosError(error) && error.response?.status === 409;
}

/**
 * Studio: the workspace as a place to build, test, preview and make pictures.
 *
 * The panel never decides what a step *is* -- the gateway detects the project and
 * returns the commands, so the same buttons work for a Vite app, a Python
 * package, a Go module or a folder of HTML. It only shows what the workspace can
 * do and what happened when it did it.
 */
export default function WorkspaceStudio({ workspaceId, workspace, isAdmin = false, first }: { first?: StudioPart; workspaceId: string; workspace?: Workspace; isAdmin?: boolean }) {
  const queryClient = useQueryClient();
  const [output, setOutput] = useState('');
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof api.studioPreview>> | null>(null);
  const [artPrompt, setArtPrompt] = useState('');
  const [artName, setArtName] = useState('');
  const [deckTitle, setDeckTitle] = useState('');
  const [deckBody, setDeckBody] = useState('# Title\n- a point\n\n---\n\n# Next\n- another');
  const [gameTitle, setGameTitle] = useState('');
  const [verdict, setVerdict] = useState<StudioVerdict | null>(null);
  const [modelPath, setModelPath] = useState('');
  const [fitMm, setFitMm] = useState('');
  const [model, setModel] = useState<StlSummary | null>(null);
  const [edit, setEdit] = useState<StlEdit | null>(null);
  const [busy, setBusy] = useState(false);
  const [music, setMusic] = useState(false);

  const profileQuery = useQuery({
    queryKey: ['studio', 'profile', workspaceId],
    queryFn: () => api.studioProfile(workspaceId),
    enabled: Boolean(workspaceId),
  });
  const assetsQuery = useQuery({
    queryKey: ['studio', 'assets', workspaceId],
    queryFn: () => api.studioAssets(workspaceId),
    enabled: Boolean(workspaceId),
  });

  const steps = stepsFor(profileQuery.data);

  const run = useMutation({
    mutationFn: (action: string) => api.studioRun(workspaceId, action),
    onMutate: () => {
      setBusy(true);
      setOutput('');
    },
    onSuccess: (result) => {
      const detail = [runSummary(result), result.stdout, result.stderr].filter(Boolean).join('\n\n');
      setOutput(detail.trim());
      if (result.ok) toast.success(runSummary(result));
      else toast.error(runSummary(result));
    },
    onError: (error) => setOutput(errorText(error, 'The step could not run')),
    onSettled: () => setBusy(false),
  });

  const startPreview = useMutation({
    mutationFn: () => api.studioPreview(workspaceId),
    onMutate: () => setBusy(true),
    onSuccess: (result) => {
      setPreview(result);
      if (result.ok) toast.success('Preview is live');
      else toast.error(result.message || 'The preview did not answer');
    },
    onError: (error) => toast.error(errorText(error, 'The preview could not start')),
    onSettled: () => setBusy(false),
  });

  const stopPreview = useMutation({
    mutationFn: () => api.studioStopPreview(workspaceId),
    onSuccess: (result) => {
      setPreview(null);
      toast.success(
        `Stopped${result.closed_ports.length ? ` (closed ${result.closed_ports.join(', ')})` : ''}`,
      );
    },
    onError: (error) => toast.error(errorText(error, 'The preview could not be stopped')),
  });

  const makeArt = useMutation({
    mutationFn: () => api.studioMakeImage(workspaceId, artPrompt.trim(), artName.trim() || undefined),
    onMutate: () => setBusy(true),
    onSuccess: (asset) => {
      toast.success(`Saved ${asset.path}`);
      queryClient.invalidateQueries({ queryKey: ['studio', 'assets', workspaceId] });
    },
    onError: (error) => toast.error(errorText(error, 'The picture could not be made')),
    onSettled: () => setBusy(false),
  });

  // A deck or game that already exists is never overwritten silently (the
  // server answers 409): the person is asked, and only a yes replaces it.
  const askToReplace = async (error: unknown, replace: () => void) => {
    const answer = await confirmDialog({
      title: 'Replace what is there?',
      body: errorText(error, 'It exists already.'),
      choices: [{ label: 'Replace', value: 'replace', danger: true }],
    });
    if (answer === 'replace') replace();
  };
  const buildDeck = useMutation({
    mutationFn: (replace: boolean) =>
      api.studioBuildDeck(workspaceId, deckBody, deckTitle.trim(), replace),
    onMutate: () => setBusy(true),
    onSuccess: (built) => toast.success(`Wrote ${built.path} (${built.slides} slides)`),
    onError: (error) => {
      if (isConflict(error)) {
        void askToReplace(error, () => buildDeck.mutate(true));
        return;
      }
      toast.error(errorText(error, 'The deck could not be built'));
    },
    onSettled: () => setBusy(false),
  });

  const scaffoldGame = useMutation({
    mutationFn: (replace: boolean) =>
      api.studioScaffoldGame(workspaceId, gameTitle.trim(), undefined, replace),
    onMutate: () => setBusy(true),
    onSuccess: (built) => toast.success(`Wrote ${built.path}`),
    onError: (error) => {
      if (isConflict(error)) {
        void askToReplace(error, () => scaffoldGame.mutate(true));
        return;
      }
      toast.error(errorText(error, 'The game could not be created'));
    },
    onSettled: () => setBusy(false),
  });

  const verify = useMutation({
    mutationFn: () => api.studioVerify(workspaceId),
    onMutate: () => setBusy(true),
    onSuccess: (result) => {
      setVerdict(result);
      if (result.ok) toast.success('The workspace works');
      else toast.error(result.hint);
    },
    onError: (error) => toast.error(errorText(error, 'The check could not run')),
    onSettled: () => setBusy(false),
  });

  const inspectModel = useMutation({
    mutationFn: () => api.stlInspect(workspaceId, modelPath.trim()),
    onMutate: () => {
      setBusy(true);
      setEdit(null);
    },
    onSuccess: (summary) => {
      setModel(summary);
      toast.success(stlVerdict(summary));
    },
    onError: (error) => toast.error(errorText(error, 'The model could not be read')),
    onSettled: () => setBusy(false),
  });

  const editModel = useMutation({
    // `fit` only when a size was typed; `center` always, so the button is never a no-op.
    mutationFn: () =>
      api.stlTransform(workspaceId, modelPath.trim(), {
        ...(Number(fitMm) > 0 ? { fit: Number(fitMm) } : {}),
        center: true,
      }),
    onMutate: () => setBusy(true),
    onSuccess: (result) => {
      setEdit(result);
      setModel(result.after);
      toast.success(`Wrote ${result.path}`);
    },
    onError: (error) => toast.error(errorText(error, 'The model could not be edited')),
    onSettled: () => setBusy(false),
  });

  const state = previewState(preview);
  const field =
    'w-full rounded-lg border border-white/10 bg-black/30 min-h-11 px-3 py-2 text-base text-white placeholder:text-slate-500 md:text-sm';


  const parts: Record<StudioPart, ReactNode> = {
    pictures: (
      <div className="rounded-xl border border-white/10 bg-black/20 p-3">
        <p className="flex items-center gap-2 text-sm font-semibold text-white">
          <ImageIcon size={16} /> Pictures
        </p>
        <input
          value={artPrompt}
          onChange={(event) => setArtPrompt(event.target.value)}
          placeholder="A friendly blue robot"
          aria-label="art prompt"
          className={`mt-2 ${field}`}
        />
        <div className="mt-2 flex gap-2">
          <input
            value={artName}
            onChange={(event) => setArtName(event.target.value)}
            placeholder="File name"
          aria-label="asset name"
            className={field}
          />
          <button
            onClick={() => makeArt.mutate()}
            disabled={busy || !artPrompt.trim()}
            className="flex shrink-0 items-center gap-2 rounded-lg bg-indigo-600 min-h-11 px-3 text-sm font-medium text-white disabled:opacity-40"
          >
            <Sparkles size={16} /> Make
          </button>
        </div>
        {(assetsQuery.data?.assets ?? []).length ? (
          <ul className="mt-2 space-y-0.5">
            {(assetsQuery.data?.assets ?? []).slice(-4).map((asset) => (
              <li key={asset.path} className="break-words text-xs text-slate-400" title={asset.prompt}>
                {asset.path}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    ),
    slides: (
      <div className="rounded-xl border border-white/10 bg-black/20 p-3">
        <p className="flex items-center gap-2 text-sm font-semibold text-white">
          <Presentation size={16} /> Slides
        </p>
        <input
          value={deckTitle}
          onChange={(event) => setDeckTitle(event.target.value)}
          placeholder="Title of the slides"
          aria-label="deck title"
          className={`mt-2 ${field}`}
        />
        <textarea
          aria-label="deck markdown"
          value={deckBody}
          onChange={(event) => setDeckBody(event.target.value)}
          rows={4}
          className={`mt-2 ${field} font-mono`}
        />
        <button
          onClick={() => buildDeck.mutate(false)}
          disabled={busy || !deckBody.trim()}
          className="mt-2 flex w-full items-center justify-center gap-1 rounded-lg border border-white/10 bg-white/5 min-h-11 px-3 text-sm font-medium text-slate-300 hover:bg-white/10 disabled:opacity-40"
        >
          <Wand2 size={16} /> Build the slides
        </button>
      </div>
    ),
    games: (
      <div className="rounded-xl border border-white/10 bg-black/20 p-3">
        <p className="flex items-center gap-2 text-sm font-semibold text-white">
          <Gamepad2 size={16} /> Games
        </p>
        <div className="mt-2 flex gap-2">
          <input
            value={gameTitle}
            onChange={(event) => setGameTitle(event.target.value)}
            placeholder="Name of the game"
          aria-label="game title"
            className={field}
          />
          <button
            onClick={() => scaffoldGame.mutate(false)}
            disabled={busy || !gameTitle.trim()}
            className="shrink-0 rounded-lg border border-purple-500/30 bg-purple-500/10 min-h-11 px-3 text-sm font-medium text-purple-300 disabled:opacity-40"
          >
            New game
          </button>
        </div>
      </div>
    ),
  };
  const rest = (Object.keys(parts) as StudioPart[]).filter((part) => part !== first);

  return (
    <div className="flex flex-col gap-3" data-testid="workspace-studio">
      {first ? parts[first] : null}
      <button
        type="button"
        onClick={() => setMusic(true)}
        className="flex min-h-14 items-center gap-3 rounded-xl border border-indigo-500/30 bg-indigo-500/10 p-3 text-left hover:bg-indigo-500/20"
      >
        <Music size={20} className="shrink-0 text-indigo-300" />
        <span>
          <span className="block text-sm font-semibold text-white">Music studio</span>
          <span className="block text-xs text-slate-400">Write songs, change a part, mix</span>
        </span>
      </button>
      {music ? (
        <Suspense fallback={null}>
          <MusicStudio workspaceId={workspaceId} onClose={() => setMusic(false)} />
        </Suspense>
      ) : null}
      <div className="rounded-xl border border-white/10 bg-black/20 p-3">
        <p className="text-sm font-semibold text-white">This project</p>
        <p className="mt-1 text-xs text-slate-300" data-testid="studio-stack">
          {stackLine(profileQuery.data)}
        </p>
        {profileQuery.data?.stack === 'unknown' ? (
          <p className="mt-1 text-xs text-slate-500">
            A deck, a game or a folder of documents works without a project file.
          </p>
        ) : null}

        <div className="mt-2 flex flex-wrap gap-2">
          {steps.map((step) => (
            <button
              key={step.name}
              onClick={() => run.mutate(step.name)}
              disabled={busy}
              title={step.command}
              className="rounded-lg border border-white/10 bg-white/5 min-h-11 px-3 text-sm font-medium text-slate-300 hover:bg-white/10 disabled:opacity-40"
            >
              {step.name.charAt(0).toUpperCase() + step.name.slice(1)}
            </button>
          ))}
          <button
            onClick={() => startPreview.mutate()}
            disabled={busy || profileQuery.data?.stack === 'unknown'}
            className="flex items-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 min-h-11 px-3 text-sm font-medium text-emerald-300 disabled:opacity-40"
          >
            <Play size={16} /> Preview
          </button>
          {state.live ? (
            <button
              onClick={() => stopPreview.mutate()}
              className="flex items-center gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 min-h-11 px-3 text-sm font-medium text-rose-300"
            >
              <Square size={16} /> Stop
            </button>
          ) : null}
        </div>

        {state.live ? (
          <a
            href={state.label}
            target="_blank"
            rel="noreferrer"
            className="mt-2 flex items-center gap-2 text-xs text-emerald-300 underline decoration-dotted"
          >
            <ExternalLink size={16} /> {state.label}
          </a>
        ) : preview ? (
          <p className="mt-2 text-xs text-amber-300">{state.label}</p>
        ) : null}
      </div>

      <div className="rounded-xl border border-white/10 bg-black/20 p-3">
        <p className="flex items-center gap-2 text-sm font-semibold text-white">
          <Stethoscope size={16} /> Check
        </p>
        <p className="mt-1 text-xs text-slate-500">
          Tries the terminal, a small program and your tests, one after the other.
        </p>
        <button
          onClick={() => verify.mutate()}
          disabled={busy}
          className="mt-2 rounded-lg border border-sky-500/30 bg-sky-500/10 min-h-11 px-3 text-sm font-medium text-sky-300 disabled:opacity-40"
        >
          Run the check
        </button>
        {verdict ? (
          <p
            className={`mt-2 text-xs ${verdict.ok ? 'text-emerald-300' : 'text-rose-300'}`}
            data-testid="studio-verdict"
          >
            {verifyLine(verdict)}
          </p>
        ) : null}
        {verdict && !verdict.shell.ok ? (
          <button
            onClick={() => verify.reset()}
            className="mt-1 text-xs text-slate-500 underline decoration-dotted"
          >
            Clear
          </button>
        ) : null}
      </div>

      <div className="rounded-xl border border-white/10 bg-black/20 p-3">
        <p className="flex items-center gap-2 text-sm font-semibold text-white">
          <Hammer size={16} /> 3D model (STL)
        </p>
        <input
          value={modelPath}
          onChange={(event) => setModelPath(event.target.value)}
          placeholder="parts/bracket.stl"
          aria-label="model path"
          className={`mt-2 ${field}`}
        />
        <div className="mt-2 flex gap-2">
          <input
            value={fitMm}
            onChange={(event) => setFitMm(event.target.value)}
            inputMode="decimal"
            placeholder="Size in mm"
          aria-label="longest side in millimetres"
            className={field}
          />
          <button
            onClick={() => inspectModel.mutate()}
            disabled={busy || !modelPath.trim()}
            className="rounded-lg border border-white/10 bg-white/5 min-h-11 px-3 text-sm font-medium text-slate-300 disabled:opacity-40"
          >
            Read
          </button>
          <button
            onClick={() => editModel.mutate()}
            disabled={busy || !modelPath.trim()}
            className="rounded-lg border border-amber-500/30 bg-amber-500/10 min-h-11 px-3 text-sm font-medium text-amber-300 disabled:opacity-40"
          >
            Edit
          </button>
        </div>
        {model ? (
          <p className="mt-2 text-xs text-slate-300" data-testid="studio-model">
            {stlSizeLine(model)} - {stlVerdict(model)}
          </p>
        ) : null}
        {edit ? (
          <p className="mt-1 text-xs text-emerald-300" data-testid="studio-model-edit">
            {stlEditLine(edit)} - saved to {edit.path}
          </p>
        ) : null}
        {model?.warnings?.length ? (
          <ul className="mt-1 list-disc pl-4 text-xs text-amber-300">
            {model.warnings.map((warning) => (
              <li key={warning}>{warning}</li>
            ))}
          </ul>
        ) : null}
      </div>

      {output ? (
        <pre className="max-h-48 overflow-auto whitespace-pre-wrap rounded-xl border border-white/10 bg-black/40 p-2 text-xs text-slate-300">
          {output}
        </pre>
      ) : null}

      {rest.map((part) => <Fragment key={part}>{parts[part]}</Fragment>)}

      {workspace ? <WorkspaceCuratorPanel workspace={workspace} isAdmin={isAdmin} /> : null}
    </div>
  );
}
