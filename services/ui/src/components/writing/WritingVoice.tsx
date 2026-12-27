import { useEffect, useState } from 'react';
import { BookUser, Loader2 } from 'lucide-react';
import Modal from '../ui/Modal';
import {
  deleteWritingVoice,
  getWritingVoice,
  learnWritingVoice,
  learnWritingVoiceFromDocuments,
  saveWritingVoice,
  writingVoiceError,
  type LearnFromDocuments,
  type WritingVoice as WritingVoiceData,
} from '../../lib/writingHelp';

const MAX = 800;
const SUPPORTED_DOC = /\.(md|markdown|txt|docx|odt|html|htm)$/i;

function supportedDocPaths(paths: string[] | undefined): string[] {
  return (paths || []).map((p) => String(p || '').trim()).filter((p) => p && SUPPORTED_DOC.test(p));
}

const ACTION = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-4 text-sm font-semibold disabled:opacity-50';
const FIELD = 'mt-1 w-full min-w-0 rounded-xl border border-white/10 bg-white/5 px-3 py-2 text-base text-white placeholder:text-slate-500';

/** "My way of writing": a personal style description used only for local writing help. */
export default function WritingVoice({ workspaceId, documentPaths }: { workspaceId?: string; documentPaths?: string[] } = {}) {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [learning, setLearning] = useState(false);
  const [learningDocs, setLearningDocs] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [voice, setVoice] = useState<WritingVoiceData>({ enabled: false, description: '' });
  const [docPathsText, setDocPathsText] = useState('');

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    void getWritingVoice()
      .then((data) => {
        if (cancelled) return;
        setVoice({
          enabled: Boolean(data.enabled),
          description: typeof data.description === 'string' ? data.description : '',
        });
      })
      .catch((err) => {
        if (!cancelled) setError(writingVoiceError(err, 'Could not load your writing voice.'));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  const show = () => {
    setLoading(true);
    setError(null);
    setNotice(null);
    const initial = supportedDocPaths(documentPaths);
    setDocPathsText((prev) => prev.trim() ? prev : initial.join('\n'));
    setOpen(true);
  };

  const onSave = async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const saved = await saveWritingVoice({
        enabled: voice.enabled,
        description: voice.description.slice(0, MAX),
      });
      setVoice({
        enabled: Boolean(saved.enabled),
        description: typeof saved.description === 'string' ? saved.description : voice.description,
      });
      setNotice('Saved.');
    } catch (err) {
      setError(writingVoiceError(err, 'Could not save your writing voice.'));
    } finally {
      setSaving(false);
    }
  };

  const onDelete = async () => {
    setDeleting(true);
    setError(null);
    setNotice(null);
    try {
      await deleteWritingVoice();
      setVoice({ enabled: false, description: '' });
      setNotice('Deleted.');
    } catch (err) {
      setError(writingVoiceError(err, 'Could not delete your writing voice.'));
    } finally {
      setDeleting(false);
    }
  };

  const onLearn = async () => {
    setLearning(true);
    setError(null);
    setNotice(null);
    try {
      const result = await learnWritingVoice();
      setVoice({ enabled: true, description: (result.draft || '').slice(0, MAX) }); // Kept only with Save.
      setNotice('Draft ready and switched on. Read it, change it if you like, then press Save.');
    } catch (err) {
      setError(writingVoiceError(err, 'Could not learn from your sent mail.'));
    } finally {
      setLearning(false);
    }
  };

  const onLearnFromDocuments = async (payload: LearnFromDocuments) => {
    setLearningDocs(true);
    setError(null);
    setNotice(null);
    try {
      const result = await learnWritingVoiceFromDocuments(payload);
      setVoice({ enabled: true, description: (result.draft || '').slice(0, MAX) }); // Kept only with Save.
      setNotice('Draft ready from your documents and switched on. Read it, change it if you like, then press Save.');
    } catch (err) {
      setError(writingVoiceError(err, 'Could not learn from your documents.'));
    } finally {
      setLearningDocs(false);
    }
  };

  const busy = loading || saving || learning || learningDocs || deleting;

  return (
    <>
      <button
        type="button"
        onClick={show}
        className="min-h-11 flex items-center gap-1.5 rounded-lg px-2 text-xs font-medium bg-white/5 border border-white/10 text-white hover:bg-white/10"
        aria-haspopup="dialog"
        aria-expanded={open}
      >
        <BookUser size={14} className="shrink-0" aria-hidden />
        My way of writing
      </button>

      <Modal isOpen={open} onClose={() => setOpen(false)} title="My way of writing" size="lg">
        <div className="space-y-4">
          <p className="text-sm text-slate-300">
            Describe how you like to write. When it is on, "Improve my text" keeps to it.
            Only you can see it, and it goes to the household&apos;s own model only, never to an online one.
          </p>

          {loading ? (
            <p className="flex items-center gap-2 text-sm text-slate-300">
              <Loader2 size={16} className="shrink-0 animate-spin" aria-hidden /> Loading...
            </p>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-sm font-medium text-white">Use my way of writing</p>
                  <p className="text-xs text-slate-400">Off until you turn it on.</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={voice.enabled}
                  aria-label="Use my way of writing"
                  onClick={() => { setVoice((v) => ({ ...v, enabled: !v.enabled })); setNotice(null); }}
                  className={`inline-flex min-h-11 min-w-[88px] items-center justify-center rounded-xl border px-3 text-sm font-semibold ${
                    voice.enabled
                      ? 'border-emerald-500/40 bg-emerald-500/15 text-emerald-300'
                      : 'border-white/10 bg-white/5 text-slate-200'
                  }`}
                >
                  {voice.enabled ? 'On' : 'Off'}
                </button>
              </div>

              <label className="block text-sm text-slate-200">
                <span className="font-medium text-white">Your description</span>
                <span className="mt-0.5 block text-xs text-slate-400">
                  In your own words. For example: greeting, closing, short or long sentences, humour, or words you like to use.
                </span>
                <textarea
                  value={voice.description}
                  onChange={(e) => { setVoice((v) => ({ ...v, description: e.target.value.slice(0, MAX) })); setNotice(null); }}
                  rows={6}
                  maxLength={MAX}
                  className={FIELD}
                  placeholder="For example: I keep messages short and friendly. I usually start with Hi and end with Thanks."
                />
                <span className="mt-1 block text-xs text-slate-400">{voice.description.length}/{MAX}</span>
              </label>

              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => void onLearn()}
                  disabled={busy}
                  className={`${ACTION} border border-white/10 bg-white/5 text-white hover:bg-white/10`}
                >
                  {learning ? <Loader2 size={16} className="shrink-0 animate-spin" aria-hidden /> : null}
                  {learning ? 'Learning...' : 'Learn from my sent mail'}
                </button>
              </div>
              {workspaceId ? (
                <div className="w-full space-y-2 rounded-xl border border-white/10 bg-white/[0.03] p-3">
                  <label className="block text-sm text-slate-200">
                    <span className="font-medium text-white">Learn from my documents</span>
                    <span className="mt-0.5 block text-xs text-slate-400">Choose workspace documents (one path per line). Supported: Word, OpenDocument, Markdown, text, HTML.</span>
                    <textarea
                      value={docPathsText}
                      onChange={(e) => { setDocPathsText(e.target.value); setNotice(null); }}
                      rows={3}
                      className={FIELD}
                      placeholder="notes/my-writing.md"
                    />
                  </label>
                  {(() => {
                    const picked = supportedDocPaths(docPathsText.split('\n'));
                    if (picked.length === 0) {
                      return <p className="text-xs text-slate-400">Add a supported document path to learn from your documents.</p>;
                    }
                    return (
                      <button
                        type="button"
                        onClick={() => void onLearnFromDocuments({ workspace_id: workspaceId, file_paths: picked })}
                        disabled={busy}
                        className={`${ACTION} border border-white/10 bg-white/5 text-white hover:bg-white/10`}
                      >
                        {learningDocs ? <Loader2 size={16} className="shrink-0 animate-spin" aria-hidden /> : null}
                        {learningDocs ? 'Learning...' : 'Learn from my documents'}
                      </button>
                    );
                  })()}
                </div>
              ) : null}

              {error && <p className="text-sm text-rose-300" role="alert">{error}</p>}
              {notice && <p className="text-sm text-emerald-300" role="status">{notice}</p>}

              <div className="flex flex-wrap gap-2 border-t border-white/10 pt-4">
                <button
                  type="button"
                  onClick={() => void onSave()}
                  disabled={busy}
                  className={`${ACTION} bg-emerald-600 text-white hover:bg-emerald-500`}
                >
                  {saving ? <Loader2 size={16} className="shrink-0 animate-spin" aria-hidden /> : null}
                  {saving ? 'Saving...' : 'Save'}
                </button>
                <button
                  type="button"
                  onClick={() => void onDelete()}
                  disabled={busy}
                  className={`${ACTION} border border-rose-500/30 bg-rose-500/10 text-rose-200 hover:bg-rose-500/20`}
                >
                  {deleting ? <Loader2 size={16} className="shrink-0 animate-spin" aria-hidden /> : null}
                  {deleting ? 'Deleting...' : 'Delete'}
                </button>
              </div>
            </>
          )}
        </div>
      </Modal>
    </>
  );
}
