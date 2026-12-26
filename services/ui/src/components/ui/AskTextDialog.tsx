import { useEffect, useRef, useState } from 'react';
import Modal from './Modal';

export interface AskTextOptions {
  title: string;
  /** What the field is for, e.g. "Name". */
  label: string;
  value?: string;
  placeholder?: string;
  hint?: string;
  confirmLabel?: string;
  /** Why this text cannot be used, or null. */
  check?: (text: string) => string | null;
}

const AskTextDialog = ({ title, label, value = '', placeholder, hint, confirmLabel = 'OK', check, answer }: AskTextOptions & { answer: (text: string | null) => void }) => {
  const [text, setText] = useState(value);
  const [tried, setTried] = useState(false);
  const fieldRef = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    // After the dialog has put the focus on its first button. The ending of a
    // file name stays unselected, so typing a new name keeps it.
    const later = setTimeout(() => {
      const dot = value.lastIndexOf('.');
      fieldRef.current?.focus();
      fieldRef.current?.setSelectionRange(0, dot > 0 ? dot : value.length);
    }, 0);
    return () => clearTimeout(later);
  }, [value]);
  const clean = text.trim();
  const wrong = clean ? (check?.(clean) ?? null) : `${label} is missing`;
  return (
    <Modal isOpen onClose={() => answer(null)} title={title} size="sm">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (wrong) setTried(true);
          else answer(clean);
        }}
      >
        <label className="block text-sm text-slate-300">
          {label}
          <input
            ref={fieldRef}
            type="text"
            value={text}
            placeholder={placeholder}
            onChange={(e) => setText(e.target.value)}
            autoCapitalize="none"
            autoCorrect="off"
            autoComplete="off"
            spellCheck={false}
            enterKeyHint="done"
            aria-invalid={tried && wrong !== null}
            className="mt-1.5 min-h-11 w-full rounded-xl border border-white/15 bg-black/30 px-3 text-base text-white outline-none focus:border-blue-500"
          />
        </label>
        {tried && wrong ? (
          <p role="alert" className="mt-2 text-sm text-red-400">{wrong}</p>
        ) : (
          hint && <p className="mt-2 text-sm text-slate-400">{hint}</p>
        )}
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={() => answer(null)}
            className="min-h-11 rounded-xl border border-white/10 bg-white/5 px-4 text-sm font-semibold text-slate-200 hover:bg-white/10"
          >
            Cancel
          </button>
          <button type="submit" className="min-h-11 rounded-xl bg-blue-600 px-4 text-sm font-semibold text-white hover:bg-blue-700">
            {confirmLabel}
          </button>
        </div>
      </form>
    </Modal>
  );
};

export default AskTextDialog;
