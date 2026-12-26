import { Check } from 'lucide-react';
import { WORKSPACE_MODES } from '../../lib/workspaceModes';
import { cn } from '../../lib/utils';
import type { WorkspaceMode } from '../../types/api';
import Modal from '../ui/Modal';

/** Choose what this workspace is used for. Files, chats and open tabs stay as they are. */
export default function ModePicker({ open, mode, onClose, onChoose }: {
  open: boolean;
  mode: WorkspaceMode;
  onClose: () => void;
  onChoose: (mode: WorkspaceMode) => void;
}) {
  return (
    <Modal isOpen={open} onClose={onClose} title="What is this workspace for?" size="lg">
      <p className="mb-3 text-sm text-slate-400">
        The right tools come first. Your files, chats and open tabs stay as they are.
      </p>
      <div role="radiogroup" aria-label="Mode" className="grid gap-2 sm:grid-cols-2">
        {WORKSPACE_MODES.map(({ id, label, hint, icon: Icon }) => (
          <button
            key={id}
            type="button"
            role="radio"
            aria-checked={id === mode}
            onClick={() => onChoose(id)}
            className={cn(
              'flex min-h-16 items-center gap-3 rounded-xl border p-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400',
              id === mode ? 'border-indigo-400 bg-indigo-500/20' : 'border-white/10 bg-white/5 hover:bg-white/10',
            )}
          >
            <Icon size={22} className="shrink-0 text-indigo-300" />
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-semibold text-white">{label}</span>
              <span className="block text-xs text-slate-400">{hint}</span>
            </span>
            {id === mode ? <Check size={18} className="shrink-0 text-indigo-300" /> : null}
          </button>
        ))}
      </div>
    </Modal>
  );
}
