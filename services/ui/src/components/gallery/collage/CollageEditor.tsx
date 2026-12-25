import React, { useState } from 'react';
import { LayoutGrid, X } from 'lucide-react';
import { type CollageLayout } from '../../../lib/collage/layouts';

interface CollageEditorProps {
  onClose: () => void;
  onSave: (result: { blob: Blob; mode: string }) => Promise<void>;
  pictures: { blob: string; url: string }[];
}

export const CollageEditor: React.FC<CollageEditorProps> = ({ onClose, onSave, pictures }) => {
  const [selectedLayout, setSelectedLayout] = useState<CollageLayout | null>(null);

  return (
    <div className="fixed inset-0 z-[100] flex flex-col bg-slate-950">
      <div className="flex h-16 items-center border-b border-white/10 px-4">
        <button onClick={onClose} className="p-2 text-white"><X /></button>
        <h2 className="flex-1 text-center font-bold text-white">Collage Editor</h2>
        <button className="rounded-lg bg-rose-600 px-4 py-2 text-sm font-semibold text-white">Save</button>
      </div>
      <div className="flex-1 p-4 text-white">
        <p className="mb-4">Select a layout for your {pictures.length} pictures:</p>
        {/* Collage grid preview and selection here */}
      </div>
    </div>
  );
};
