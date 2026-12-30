import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import {
  BarChart3,
  Camera,
  FileText,
  ImageIcon,
  Loader2,
  Mic,
  Paperclip,
  Pencil,
  Plus,
  Send,
  Sparkles,
  Square,
  X,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../services/api';
import type { ExecutionResponse } from '../../types/api';
import { formatBytes, linkToPreview, MAX_ATTACHMENT_BYTES, plainText, sourceText, withoutPreview, type TalkMessage } from './chatModel';
import SendAsSelector from './SendAsSelector';
import { useAudioRecorder } from '../../hooks/useAudioRecorder';
import { blobToBase64 } from '../../lib/base64';
import type { SendAs } from './sendAsPref';
import { isImeKey } from '../../lib/keyboard';
import { usePhotoEditGate } from '../photoEditor/usePhotoEditGate';
import { editedFile } from '../../lib/photoEdit/files';
import type { EffectKind } from '../../lib/messageEffects';
import EffectSendButton from '../conversation/EffectSendButton';
import { LinkCardDraft } from '../conversation/LinkCard';
import { FAMILY_LOOK } from '../conversation/looks';
import { useChatLinkPreview } from '../../hooks/useChatLinkPreview';
import { subscribeStagedShare, takeStagedShare } from './shareTargetHandoff';
import { Capacitor } from '@capacitor/core';
import type { ShareTargetAttachment } from '../../plugins/shareTarget';

interface VoicePayload {
  audio_base64: string;
  mime_type: string;
  caption?: string;
}

interface MentionOption {
  id: string;
  label: string;
  jarvis?: boolean;
}

interface ComposerProps {
  token: string;
  disabled: boolean;
  replyTo: TalkMessage | null;
  onCancelReply: () => void;
  editing: TalkMessage | null;
  onCancelEdit: () => void;
  onSaveEdit: (text: string) => void;
  onSend: (text: string, effect?: EffectKind) => void;
  onSendVoice: (payload: VoicePayload) => Promise<boolean>;
  sendingVoice: boolean;
  staged: File[];
  onStage: (files: File[]) => void;
  onUnstage: (index: number) => void;
  /** Put an edited picture in place of the staged one (the photo editor's result). */
  onReplaceStaged?: (index: number, file: File) => void;
  onSendFiles: (caption: string) => Promise<boolean>;
  sendingFiles: boolean;
  onNewPoll: () => void;
  isAdmin: boolean;
  sendAs: SendAs;
  onSendAsChange: (next: SendAs) => void;
  /** Shortcuts shown as chips above the input (verse, games, create...). */
  quickActions?: QuickAction[];
  /**
   * Unsent text per conversation, owned by the chat so it outlives this box
   * (the box is not shown while a private chat is open). Without it the text
   * typed for one conversation stayed in the box when another was opened, and
   * went to the wrong people.
   */
  drafts?: Map<string, string>;
}

export interface QuickAction {
  key: string;
  label: string;
  icon: ReactNode;
  onSelect: () => void;
}

const MAX_INPUT_HEIGHT_PX = 140;
/** An address is looked up once it has stood still this long, not at every letter. */
const PREVIEW_AFTER_MS = 600;
const JARVIS_OPTION: MentionOption = { id: 'Jarvis', label: 'Jarvis', jarvis: true };
/** Shared files whose bytes could not be read here; shown by name and size only, never previewed. */
const metadataOnlyFiles = new WeakSet<File>();

/**
 * Read a shared attachment from the app cache into a real File, so the normal
 * attachment tray and send path work unchanged. On Android the content URI is
 * turned into a URL the webview can fetch; on the web it already is one.
 */
async function sharedAttachmentFile(att: ShareTargetAttachment): Promise<File> {
  const type = att.mimeType || 'application/octet-stream';
  try {
    const src = typeof Capacitor.convertFileSrc === 'function' ? Capacitor.convertFileSrc(att.uri) : att.uri;
    const response = await fetch(src);
    if (response.ok) {
      const blob = await response.blob();
      if (blob.size > 0) return new File([blob], att.name, { type, lastModified: Date.now() });
    }
  } catch {
    // Fall back to showing the attachment by its name and size.
  }
  const file = new File([], att.name, { type, lastModified: Date.now() });
  if (att.size > 0) {
    try {
      Object.defineProperty(file, 'size', { value: att.size });
    } catch {
      // Keep the empty file's own size.
    }
  }
  metadataOnlyFiles.add(file);
  return file;
}

/** The "@na" being typed just before the caret, if any. */
function mentionQuery(text: string, caret: number): { start: number; query: string } | null {
  const before = text.slice(0, caret);
  const match = /(^|\s)@([\w.-]*)$/.exec(before);
  if (!match) return null;
  return { start: before.length - match[2].length - 1, query: match[2] };
}

/** Talk's mention syntax: @id, quoted when the id has spaces or symbols. */
function mentionToken(id: string): string {
  return /^[\w.-]+$/.test(id) ? `@${id}` : `@"${id}"`;
}

export default function Composer({
  token,
  disabled,
  replyTo,
  onCancelReply,
  editing,
  onCancelEdit,
  onSaveEdit,
  onSend,
  onSendVoice,
  sendingVoice,
  staged,
  onStage,
  onUnstage,
  onReplaceStaged,
  onSendFiles,
  sendingFiles,
  onNewPoll,
  isAdmin,
  quickActions = [],
  sendAs,
  onSendAsChange,
  drafts,
}: ComposerProps) {
  const [draft, setDraft] = useState(() => drafts?.get(token) ?? '');
  const [caret, setCaret] = useState(0);
  const [menuOpen, setMenuOpen] = useState(false);
  const [clip, setClip] = useState<{ url: string; base64: string; mimeType: string } | null>(null);
  const [caption, setCaption] = useState('');

  // Another conversation opened: show its own unsent text, and drop a recorded
  // clip, which was meant for the conversation it was recorded in. Adjusted
  // during render, so the old text is never painted under the new name. The
  // text typed before the first conversation loaded (token '') is kept.
  const [draftToken, setDraftToken] = useState(token);
  if (draftToken !== token) {
    setDraftToken(token);
    if (draftToken) {
      setDraft(drafts?.get(token) ?? '');
      setCaret(0);
    }
    setMenuOpen(false);
    if (clip) {
      URL.revokeObjectURL(clip.url);
      setClip(null);
      setCaption('');
    }
  }
  // Remember the text as it is typed (never a message being edited, which is
  // not a draft and is gone once the edit ends).
  const editingNow = Boolean(editing);
  useEffect(() => {
    if (drafts && token && !editingNow) drafts.set(token, draft);
  }, [drafts, token, draft, editingNow]);
  // Text and attachments shared in from another app for this conversation go below what is
  // already written, into the tray until Send. Not while a sent message is being edited: it
  // waits for the person's own next message.
  const onStageRef = useRef(onStage);
  const activeTokenRef = useRef(token);
  useEffect(() => {
    onStageRef.current = onStage;
    activeTokenRef.current = token;
  });
  const shareTakeGen = useRef(0);
  useEffect(() => {
    if (!drafts || !token || editingNow) return;
    const effectToken = token;
    const take = () => {
      const shared = takeStagedShare(token);
      if (!shared) return;
      const gen = ++shareTakeGen.current;
      const sharedText = shared.text;
      if (typeof sharedText === 'string' && sharedText.length > 0) {
        setDraft((written) => (written ? `${written}\n${sharedText}` : sharedText));
      }
      const attachments = shared.attachments || [];
      if (attachments.length > 0) {
        void Promise.all(attachments.map(sharedAttachmentFile)).then((files) => {
          if (shareTakeGen.current === gen && activeTokenRef.current === effectToken) {
            onStageRef.current(files);
          }
        });
      }
    };
    queueMicrotask(take);
    const unsubscribe = subscribeStagedShare(take);
    return () => {
      unsubscribe();
    };
  }, [drafts, token, editingNow]);
  const recorder = useAudioRecorder({
    // Preview before sending: recording is easy to do by accident, and a
    // caption often carries the point of a voice note.
    onRecorded: (blob) =>
      void blobToBase64(blob).then((base64) => setClip({ url: URL.createObjectURL(blob), base64, mimeType: blob.type })),
    onError: (reason) =>
      toast.error(
        reason === 'unavailable'
          ? 'Recording is not available on this device'
          : reason === 'empty'
            ? 'Nothing was recorded. Check the microphone and try again.'
            : 'Microphone permission is needed to record a voice message',
      ),
  });
  const recording = recorder.recording;
  const [mentionOptions, setMentionOptions] = useState<MentionOption[]>([]);
  const [mentionIndex, setMentionIndex] = useState(0);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const photoRef = useRef<HTMLInputElement | null>(null);
  const cameraRef = useRef<HTMLInputElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);

  // Grow with the text, up to a few lines, like every mobile messenger.
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, MAX_INPUT_HEIGHT_PX)}px`;
  }, [draft]);

  useEffect(() => {
    if (replyTo) inputRef.current?.focus();
  }, [replyTo]);

  // Entering edit mode loads the message into the box; leaving it clears it.
  const editingId = editing?.id;
  useEffect(() => {
    if (editingId === undefined) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- seeding the editor from the chosen message
    setDraft(sourceText(editing?.message));
    inputRef.current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when a different message is chosen
  }, [editingId]);

  // The card the message will have, with a button to leave it out.
  const link = useMemo(() => (editing ? null : linkToPreview(draft)), [draft, editing]);
  const [dropped, setDropped] = useState<ReadonlySet<string>>(() => new Set());
  const wantedLink = link && !dropped.has(link) ? link : null;
  const [steadyLink, setSteadyLink] = useState<string | null>(null);
  useEffect(() => {
    const timer = window.setTimeout(() => setSteadyLink(wantedLink), wantedLink ? PREVIEW_AFTER_MS : 0);
    return () => window.clearTimeout(timer);
  }, [wantedLink]);
  const linkPreview = useChatLinkPreview(token, wantedLink && steadyLink === wantedLink ? wantedLink : null);

  const mention = useMemo(() => mentionQuery(draft, caret), [draft, caret]);

  // Suggestions: Jarvis first, then the people Talk can mention in this room.
  useEffect(() => {
    if (!mention || !token) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- closing the suggestion list
      setMentionOptions([]);
      return;
    }
    const q = mention.query.toLowerCase();
    const base = 'jarvis'.startsWith(q) ? [JARVIS_OPTION] : [];
    setMentionOptions(base);
    setMentionIndex(0);
    let live = true;
    const timer = window.setTimeout(async () => {
      try {
        const res: ExecutionResponse = await api.getTalkMentions(token, mention.query);
        const list = ((res.detail as { mentions?: Array<{ id?: string; label?: string; mention_id?: string }> } | undefined)?.mentions || [])
          .filter((m) => m.id && m.id !== 'all')
          .map((m) => ({ id: String(m.mention_id || m.id), label: String(m.label || m.id) }));
        if (live) setMentionOptions([...base, ...list].slice(0, 6));
      } catch {
        // Suggestions are a convenience; typing the name still works.
      }
    }, 200);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [mention, token]);

  const pickMention = (option: MentionOption) => {
    if (!mention) return;
    const before = draft.slice(0, mention.start);
    const after = draft.slice(caret);
    let next: string;
    let nextCaret: number;
    if (option.jarvis) {
      // Jarvis answers messages that *start* with @Jarvis, wherever you typed it.
      const rest = `${before}${after}`.trim();
      next = `@Jarvis ${rest}`;
      nextCaret = next.length;
    } else {
      const insert = `${mentionToken(option.id)} `;
      next = `${before}${insert}${after}`;
      nextCaret = before.length + insert.length;
    }
    setDraft(next);
    setMentionOptions([]);
    requestAnimationFrame(() => {
      inputRef.current?.focus();
      inputRef.current?.setSelectionRange(nextCaret, nextCaret);
      setCaret(nextCaret);
    });
  };

  const pickPhoto = () => photoRef.current?.click();
  const pickCamera = () => cameraRef.current?.click();
  const pickFile = () => fileRef.current?.click();

  const askJarvis = () => {
    setMenuOpen(false);
    if (!/^\s*@jarvis\b/i.test(draft)) setDraft(`@Jarvis ${draft.trimStart()}`);
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  // The photo editor, on the phone only: a picture is edited before it is attached, and only the
  // edited picture is sent (family chats are not end-to-end encrypted, so no recipe is kept anywhere).
  const editGate = usePhotoEditGate({ maxBytes: MAX_ATTACHMENT_BYTES, doneLabel: 'Done', asIsLabel: 'Use as is' });

  /** Edit a staged picture; the edited one takes its place in the tray. */
  const editStaged = async (index: number) => {
    const file = staged[index];
    if (!file || !onReplaceStaged) return;
    const choice = await editGate.ask(file);
    if (choice?.kind === 'edited' && choice.result.blob !== file) onReplaceStaged(index, editedFile(choice.result, file.name));
  };

  /**
   * A picture from the photo picker or the camera opens the editor first
   * (Done, or Use as is; closing it attaches nothing). Several at once, and
   * anything else, go straight to the tray, where each picture has Edit.
   */
  const stagePicked = async (list: File[]) => {
    const only = list.length === 1 ? list[0] : null;
    if (!only || !editable(only) || only.size > MAX_ATTACHMENT_BYTES) {
      stage(list);
      return;
    }
    const choice = await editGate.ask(only);
    if (!choice) return;
    stage([choice.kind === 'edited' && choice.result.blob !== only ? editedFile(choice.result, only.name) : only]);
  };

  const stage = (files: FileList | File[] | null) => {
    const list = Array.from(files || []);
    const tooBig = list.filter((f) => f.size > MAX_ATTACHMENT_BYTES);
    if (tooBig.length) toast.error(`${tooBig.map((f) => f.name).join(', ')} is over 25 MB`);
    const ok = list.filter((f) => f.size <= MAX_ATTACHMENT_BYTES);
    if (ok.length) onStage(ok);
  };

  const submit = async (effect?: EffectKind) => {
    const text = link && dropped.has(link) ? withoutPreview(draft.trim(), link) : draft.trim();
    if (disabled) return;
    if (editing) {
      if (text) onSaveEdit(text);
      setDraft('');
      return;
    }
    if (staged.length) {
      if (await onSendFiles(text)) setDraft('');
      return;
    }
    if (!text) return;
    if (effect) onSend(text, effect);
    else onSend(text);
    setDraft('');
  };

  const startRecording = async () => {
    if (disabled) {
      toast.error('Pick a conversation first');
      return;
    }
    await recorder.start();
  };

  const stopRecording = recorder.stop;

  const discardClip = () => {
    if (clip) URL.revokeObjectURL(clip.url);
    setClip(null);
    setCaption('');
  };

  const sendClip = async () => {
    if (!clip) return;
    const sent = await onSendVoice({ audio_base64: clip.base64, mime_type: clip.mimeType, caption: caption.trim() });
    if (sent) discardClip();
  };

  const hasText = draft.trim().length > 0;
  const canSend = hasText || staged.length > 0;
  const adminMode = isAdmin && sendAs === 'admin';
  const toJarvis = /^\s*@jarvis\b/i.test(draft);

  return (
    <div
      className="shrink-0 border-t border-white/5 bg-slate-950/80 px-2 pt-2 pb-[max(0.5rem,var(--safe-bottom))] backdrop-blur sm:px-3"
      onPaste={(event) => {
        const files = Array.from(event.clipboardData?.files || []);
        if (files.length) {
          event.preventDefault();
          stage(files);
        }
      }}
    >
      <input ref={photoRef} type="file" accept="image/*,video/*" multiple hidden data-testid="composer-photo-input" onChange={(e) => { const files = Array.from(e.target.files || []); e.target.value = ''; void stagePicked(files); }} />
      <input ref={cameraRef} type="file" accept="image/*" capture="environment" hidden data-testid="composer-camera-input" onChange={(e) => { const files = Array.from(e.target.files || []); e.target.value = ''; void stagePicked(files); }} />
      {editGate.element && createPortal(editGate.element, document.body)}
      <input ref={fileRef} type="file" multiple hidden aria-label="Attach files" onChange={(e) => { stage(e.target.files); e.target.value = ''; }} />

      {editing && (
        <div className="mb-2 flex items-center gap-2 rounded-xl border-l-2 border-amber-400 bg-white/5 px-3 py-1.5" data-testid="edit-preview">
          <Pencil size={13} className="text-amber-300" />
          <p className="flex-1 text-xs font-semibold text-amber-200">Editing message</p>
          <button
            type="button"
            aria-label="Cancel edit"
            className="p-1 text-slate-400 hover:text-slate-100"
            onClick={() => {
              setDraft('');
              onCancelEdit();
            }}
          >
            <X size={14} />
          </button>
        </div>
      )}

      {replyTo && !editing && (
        <div className="mb-2 flex items-center gap-2 rounded-xl border-l-2 border-purple-400 bg-white/5 px-3 py-1.5" data-testid="reply-preview">
          <div className="min-w-0 flex-1">
            <p className="text-xs font-semibold text-purple-200">Replying to {replyTo.actor_display_name || 'message'}</p>
            <p className="truncate text-xs text-slate-400">{plainText(replyTo.message)}</p>
          </div>
          <button type="button" aria-label="Cancel reply" className="flex items-center justify-center p-1 pointer-coarse:min-h-11 pointer-coarse:min-w-11 rounded-lg text-slate-400 hover:text-slate-100" onClick={onCancelReply}>
            <X size={14} />
          </button>
        </div>
      )}

      {wantedLink && (linkPreview.loading || linkPreview.preview) && (
        <div className="mb-2 overflow-hidden rounded-xl">
          <LinkCardDraft
            ids="chat-link"
            draft={linkPreview.preview ? { status: 'ready', url: wantedLink, preview: linkPreview.preview } : { status: 'loading', url: wantedLink }}
            onDismiss={() => setDropped((known) => new Set(known).add(wantedLink))}
          />
        </div>
      )}

      {staged.length > 0 && (
        <div className="mb-2 flex gap-2 overflow-x-auto pb-1" data-testid="attachment-tray">
          {staged.map((file, index) => (
            <StagedFile
              key={`${file.name}-${file.lastModified}-${index}`}
              file={file}
              onRemove={() => onUnstage(index)}
              onEdit={onReplaceStaged && editable(file) ? () => void editStaged(index) : undefined}
            />
          ))}
        </div>
      )}

      {clip && (
        <div className="mb-2 space-y-2 rounded-2xl border border-white/10 bg-white/5 p-2" data-testid="voice-preview">
          <p className="text-xs text-slate-300">Recorded clip ready</p>
          <audio controls src={clip.url} className="h-9 w-full" />
          <input
            value={caption}
            onChange={(event) => setCaption(event.target.value)}
            placeholder="Add a caption (optional)"
            aria-label="Voice message caption"
            className="glass-input w-full text-base sm:text-sm"
          />
          <div className="flex gap-2">
            <button type="button" className="glass-button flex-1 min-h-11 px-3 py-2 text-sm" disabled={sendingVoice} onClick={() => void sendClip()}>
              {sendingVoice ? <Loader2 size={15} className="animate-spin" /> : <Send size={15} />} Send voice
            </button>
            <button type="button" className="glass-button px-3 py-2 text-sm" onClick={discardClip}>
              Discard
            </button>
          </div>
        </div>
      )}

      {!editing && (
        // py-1 leaves room for the chips' invisible 44px touch area (overflow clips it).
        <div className="-mx-1 mb-1 flex items-center gap-1.5 overflow-x-auto px-1 py-1 [scrollbar-width:none]" data-testid="quick-actions">
          <QuickChip icon={<Sparkles size={14} className="text-fuchsia-300" />} label="@Jarvis" onSelect={askJarvis} />
          {quickActions.map((action) => (
            <QuickChip key={action.key} icon={action.icon} label={action.label} onSelect={action.onSelect} />
          ))}
          <QuickChip icon={<BarChart3 size={14} className="text-amber-300" />} label="Poll" onSelect={onNewPoll} />
          {isAdmin && (
            <span className="ml-auto shrink-0 pl-1">
              <SendAsSelector value={sendAs} onChange={onSendAsChange} />
            </span>
          )}
        </div>
      )}

      <div className="relative flex items-end gap-1.5">
        {mentionOptions.length > 0 && (
          <ul
            className="absolute bottom-14 left-12 z-20 w-64 overflow-hidden rounded-2xl border border-white/10 bg-slate-900 shadow-xl"
            role="listbox"
            aria-label="Mention suggestions"
          >
            {mentionOptions.map((option, index) => (
              <li key={`${option.id}-${index}`}>
                <button
                  type="button"
                  role="option"
                  aria-selected={index === mentionIndex}
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => pickMention(option)}
                  className={`flex w-full items-center gap-2 px-3 py-2 text-left text-sm ${index === mentionIndex ? 'bg-white/10' : 'hover:bg-white/5'}`}
                >
                  {option.jarvis ? (
                    <span className="flex h-6 w-6 items-center justify-center rounded-full bg-gradient-to-br from-fuchsia-500 to-indigo-500 text-white">
                      <Sparkles size={12} />
                    </span>
                  ) : (
                    <span className="flex h-6 w-6 items-center justify-center rounded-full bg-white/10 text-xs font-bold">
                      {option.label.slice(0, 2).toUpperCase()}
                    </span>
                  )}
                  <span className="flex-1 truncate text-slate-100">{option.label}</span>
                  {option.jarvis && <span className="text-xs text-fuchsia-300">AI assistant</span>}
                </button>
              </li>
            ))}
          </ul>
        )}

        <div className="relative">
          <button
            type="button"
            className="flex min-h-11 min-w-11 items-center justify-center rounded-full bg-white/[0.07] text-sky-300 hover:bg-white/[0.12]"
            aria-label="More options"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((v) => !v)}
            disabled={Boolean(editing)}
          >
            <Plus size={20} className={`transition ${menuOpen ? 'rotate-45' : ''}`} />
          </button>
          {menuOpen && (
            <div className="absolute bottom-12 left-0 z-20 w-52 rounded-2xl border border-white/10 bg-slate-900 p-1 shadow-xl" role="menu">
              <MenuItem icon={<Sparkles size={15} className="text-fuchsia-300" />} label="Ask Jarvis" onSelect={askJarvis} close={() => setMenuOpen(false)} />
              <MenuItem icon={<ImageIcon size={15} className="text-sky-300" />} label="Photo or video" onSelect={pickPhoto} close={() => setMenuOpen(false)} />
              <MenuItem icon={<Camera size={15} className="text-emerald-300" />} label="Camera" onSelect={pickCamera} close={() => setMenuOpen(false)} />
              <MenuItem icon={<Paperclip size={15} className="text-amber-300" />} label="File" onSelect={pickFile} close={() => setMenuOpen(false)} />
              <MenuItem icon={<BarChart3 size={15} className="text-fuchsia-300" />} label="New poll" onSelect={onNewPoll} close={() => setMenuOpen(false)} />
            </div>
          )}
        </div>

        <textarea
          ref={inputRef}
          value={draft}
          onChange={(event) => {
            setDraft(event.target.value);
            setCaret(event.target.selectionStart ?? event.target.value.length);
          }}
          onSelect={(event) => setCaret((event.target as HTMLTextAreaElement).selectionStart ?? 0)}
          onKeyDown={(event) => {
            if (mentionOptions.length > 0 && !isImeKey(event)) {
              if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault();
                const step = event.key === 'ArrowDown' ? 1 : -1;
                setMentionIndex((i) => (i + step + mentionOptions.length) % mentionOptions.length);
                return;
              }
              if (event.key === 'Enter' || event.key === 'Tab') {
                event.preventDefault();
                pickMention(mentionOptions[mentionIndex]);
                return;
              }
              if (event.key === 'Escape') {
                setMentionOptions([]);
                return;
              }
            }
            if (event.key === 'Enter' && !event.shiftKey && !isImeKey(event)) {
              event.preventDefault();
              void submit();
            }
            if (event.key === 'Escape') {
              if (editing) {
                setDraft('');
                onCancelEdit();
              } else if (replyTo) onCancelReply();
            }
          }}
          rows={1}
          placeholder={
            editing ? 'Edit message' : staged.length ? 'Add a caption' : adminMode ? 'Message as Admin' : 'Message, or @Jarvis to ask'
          }
          aria-label="Message"
          className={`min-h-11 flex-1 resize-none rounded-3xl border bg-slate-900 px-4 py-2.5 text-base leading-snug text-slate-100 placeholder:text-slate-500 focus:outline-none sm:text-[15px] ${
            toJarvis
              ? 'border-fuchsia-400/50 focus:border-fuchsia-400/80'
              : adminMode
                ? 'border-amber-400/40 focus:border-amber-400/70'
                : 'border-white/10 focus:border-purple-400/50'
          }`}
        />

        {canSend || editing ? (
          <EffectSendButton
            look={FAMILY_LOOK}
            // An effect goes with words: an edit is not sent again, and a file is a message of its own.
            effects={!editing && !staged.length && hasText}
            className={`flex min-h-11 min-w-11 items-center justify-center rounded-full text-white transition disabled:opacity-50 ${
              toJarvis ? 'bg-gradient-to-br from-fuchsia-500 to-indigo-500' : 'bg-gradient-to-br from-purple-500 to-indigo-600 shadow-lg shadow-purple-500/30'
            }`}
            onSend={(effect) => void submit(effect)}
            disabled={disabled || sendingFiles || (Boolean(editing) && !hasText)}
            label={editing ? 'Save edit' : toJarvis ? 'Ask Jarvis' : 'Send message'}
          >
            {sendingFiles ? <Loader2 size={18} className="animate-spin" /> : toJarvis ? <Sparkles size={18} /> : <Send size={18} />}
          </EffectSendButton>
        ) : (
          <button
            type="button"
            className={`flex min-h-11 min-w-11 items-center justify-center rounded-full transition ${
              recording ? 'animate-pulse bg-rose-500 text-white' : 'text-slate-300 hover:bg-white/10'
            }`}
            onClick={() => (recording ? stopRecording() : void startRecording())}
            disabled={sendingVoice}
            aria-label={recording ? 'Stop recording' : 'Record a voice message'}
            aria-pressed={recording}
          >
            {recording ? <Square size={16} /> : <Mic size={20} />}
          </button>
        )}
      </div>
    </div>
  );
}

function QuickChip({ icon, label, onSelect }: { icon: ReactNode; label: string; onSelect: () => void }) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className="relative inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-full before:absolute before:inset-x-0 before:-inset-y-1 before:content-[''] border border-white/10 bg-slate-800/80 px-3 text-[12px] font-medium text-slate-100 hover:border-purple-400/40 hover:bg-slate-800"
    >
      {icon}
      {label}
    </button>
  );
}

function MenuItem({ icon, label, onSelect, close }: { icon: ReactNode; label: string; onSelect: () => void; close: () => void }) {
  return (
    <button
      type="button"
      role="menuitem"
      className="flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-left text-sm text-slate-100 hover:bg-white/10"
      onClick={() => {
        close();
        onSelect();
      }}
    >
      {icon} {label}
    </button>
  );
}

/** Pictures the photo editor can open (not a vector drawing, a HEIC the phone may not read, or anything else). */
function editable(file: File): boolean {
  return !metadataOnlyFiles.has(file) && ['image/jpeg', 'image/png', 'image/gif', 'image/webp'].includes(file.type);
}

function StagedFile({ file, onRemove, onEdit }: { file: File; onRemove: () => void; onEdit?: () => void }) {
  const isImage = file.type.startsWith('image/') && !metadataOnlyFiles.has(file);
  const url = useMemo(() => (isImage ? URL.createObjectURL(file) : null), [file, isImage]);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);
  return (
    <div className="relative shrink-0">
      {url ? (
        <img src={url} alt={file.name} className="h-20 w-20 rounded-xl object-cover pointer-coarse:h-24 pointer-coarse:w-24" />
      ) : (
        <div className="flex h-20 w-40 flex-col justify-center rounded-xl bg-white/10 px-3">
          <FileText size={16} className="text-slate-300" />
          <span className="mt-1 truncate text-xs text-slate-100">{file.name}</span>
          <span className="text-xs text-slate-400">{formatBytes(file.size)}</span>
        </div>
      )}
      {onEdit && (
        <button
          type="button"
          aria-label={`Edit ${file.name}`}
          onClick={onEdit}
          data-testid="staged-edit"
          className="absolute bottom-1 left-1 flex min-h-8 items-center gap-1 rounded-full bg-black/65 px-2 text-xs font-semibold text-white shadow pointer-coarse:min-h-11"
        >
          <Pencil size={11} aria-hidden /> Edit
        </button>
      )}
      <button
        type="button"
        aria-label={`Remove ${file.name}`}
        onClick={onRemove}
        className="absolute -right-1.5 -top-1.5 flex h-6 w-6 items-center justify-center pointer-coarse:right-0 pointer-coarse:top-0 pointer-coarse:h-11 pointer-coarse:w-11 pointer-coarse:items-start pointer-coarse:justify-end pointer-coarse:p-1"
      >
        {/* A small round badge to look at; on a touch screen the button around it is a full 44px target. */}
        <span className="flex h-6 w-6 items-center justify-center rounded-full bg-slate-800 text-slate-200 shadow" aria-hidden>
          <X size={12} />
        </span>
      </button>
    </div>
  );
}
