import { useRef, useState } from 'react';
import { Capacitor } from '@capacitor/core';
import { useQuery } from '@tanstack/react-query';
import { Download, Loader2, Pencil, Printer } from 'lucide-react';
import toast from 'react-hot-toast';
import Modal from '../../ui/Modal';
import { errorText } from '../../../lib/errorText';
import { saveBlob } from '../../../lib/saveFile';
import { clock, sheetFit, songName, type SongSheet } from '../../../lib/songs';
import { api } from '../../../services/api';
import EditSheets from './EditSheets';

const button = 'flex min-h-11 items-center justify-center gap-2 rounded-xl px-4 text-sm font-semibold';
const PAGES = [{ file: 'chords.html', label: 'Words and chords' }, { file: 'sheet.html', label: 'Sheet music' }] as const;
const FILES = [
  { file: 'song.mid', label: 'MIDI' },
  { file: 'song.musicxml', label: 'MusicXML, for MuseScore' },
  { file: 'song.chordpro', label: 'ChordPro' },
] as const;

function SheetPage({ workspaceId, path, title, onClose }: { workspaceId: string; path: string; title: string; onClose: () => void }) {
  const frame = useRef<HTMLIFrameElement | null>(null);
  const canPrint = Capacitor.getPlatform() !== 'android';
  const page = useQuery({
    queryKey: ['studio', 'sheet', workspaceId, path],
    queryFn: async () => (await api.fetchWorkspaceFileRaw(workspaceId, path)).text(),
  });
  const save = () => {
    if (!page.data) return;
    saveBlob(new Blob([page.data], { type: 'text/html' }), path).catch((error) => toast.error(errorText(error, 'The page could not be saved')));
  };
  return (
    <Modal isOpen onClose={onClose} title={title} size="5xl">
      {page.data ? (
        <div className="space-y-3">
          {/* Same origin so it can be printed from here; no scripts can run in it. */}
          <iframe ref={frame} title={title} sandbox="allow-same-origin allow-modals" srcDoc={page.data} className="h-[65vh] w-full rounded-xl border border-white/10 bg-white" data-testid="sheet-page" />
          <div className="flex flex-col gap-2 sm:flex-row sm:justify-end">
            <button type="button" onClick={save} className={`${button} bg-white/5 text-slate-200 hover:bg-white/10`}><Download size={16} aria-hidden /> Save as a file</button>
            {canPrint && <button type="button" onClick={() => frame.current?.contentWindow?.print()} className={`${button} bg-indigo-600 text-white hover:bg-indigo-500`}><Printer size={16} aria-hidden /> Print</button>}
          </div>
          {!canPrint && <p className="text-sm text-slate-400">To print, save the page and open it in your browser.</p>}
        </div>
      ) : page.isError ? <p role="alert" className="py-6 text-sm text-rose-300">{errorText(page.error, 'The page could not be opened')}</p>
        : <p className="flex h-24 items-center gap-2 text-sm text-slate-400"><Loader2 size={18} className="animate-spin" /> Opening the page</p>}
    </Modal>
  );
}

/** The chords and notes that were written from one song. */
export default function SongSheets({ workspaceId, sheets, onChanged }: { workspaceId: string; sheets: SongSheet[]; onChanged: () => void }) {
  const [open, setOpen] = useState<{ path: string; title: string } | null>(null);
  const [editing, setEditing] = useState<SongSheet | null>(null);
  const download = (path: string) => {
    api.fetchWorkspaceFileRaw(workspaceId, path).then((file) => saveBlob(file, path))
      .catch((error) => toast.error(errorText(error, 'The file could not be saved')));
  };
  return (
    <div className="space-y-3">
      {sheets.map((sheet) => {
        const about = sheet.details;
        return (
          <div key={sheet.path} className="space-y-3 rounded-2xl border border-white/10 p-3" data-testid="song-sheet">
            <div>
              <p className="break-words font-semibold text-slate-100">{songName(sheet.path)}</p>
              <p className="text-sm text-slate-400">{[about.key && `Key ${about.key}`, about.bpm && `${about.bpm} beats a minute`, about.duration_s && clock(about.duration_s)].filter(Boolean).join(' | ')}</p>
              {about.chords?.length ? <p className="mt-1 text-sm text-slate-300">Chords: {about.chords.join(', ')}</p> : null}
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              {PAGES.map((page) => (
                <button key={page.file} type="button" onClick={() => setOpen({ path: `${sheet.path}/${page.file}`, title: page.label })} className={`${button} bg-indigo-600 text-white hover:bg-indigo-500`}>{page.label}</button>
              ))}
            </div>
            {about.files?.includes('song.json')
              ? <button type="button" onClick={() => setEditing(sheet)} className={`${button} w-full border border-indigo-400/60 text-indigo-100 hover:bg-indigo-500/10`}><Pencil size={16} aria-hidden /> Change chords, notes and words</button>
              : <p className="text-sm text-slate-400">These were written before they could be changed by hand. Have them written once more below, then you can.</p>}
            <div className="flex flex-wrap gap-2">
              {FILES.map((one) => (
                <button key={one.file} type="button" onClick={() => download(`${sheet.path}/${one.file}`)} className={`${button} border border-white/10 text-slate-200 hover:bg-white/5`}><Download size={16} aria-hidden /> {one.label}</button>
              ))}
            </div>
            <p className="text-sm text-slate-400">{sheetFit(about)}</p>
            {about.warnings?.map((warning) => <p key={warning} className="text-sm text-amber-300">{warning}</p>)}
          </div>
        );
      })}
      {editing && <EditSheets workspaceId={workspaceId} sheet={editing} onClose={() => setEditing(null)} onChanged={onChanged} />}
      {open && <SheetPage workspaceId={workspaceId} path={open.path} title={open.title} onClose={() => setOpen(null)} />}
    </div>
  );
}
