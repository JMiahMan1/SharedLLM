import { useCallback, useState } from 'react';
import type { CollageLayout, COLLAGE_LAYOUTS, isValidCollageCount } from './CollageModel';
import type { GalleryItem } from '../chat/privateGalleryModel';

/** Props for the Collage component. */
export interface CollageProps {
  /** Pictures available to pick from. */
  pictures: GalleryItem[];
  /** Callback when the collage is saved. */
  onSave: (collageBlob: string, mime: string, width: number, height: number) => void;
  /** Callback when the collage is cancelled. */
  onCancel: () => void;
}

/** The collage editor component. */
export function Collage({ pictures, onSave, onCancel }: CollageProps) {
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [layoutId, setLayoutId] = useState<string>('4-grid');

  // Compute which layout applies to the selection
  const layout = isValidCollageCount(selectedIds.length)
    ? COLLAGE_LAYOUTS.find((l) => l.count === selectedIds.length)
    : undefined;

  const handleSelectChange = useCallback((newSelected: string[]) => {
    setSelectedIds(newSelected);
  }, []);

  const handleLayoutChange = useCallback((newLayoutId: string) => {
    setLayoutId(newLayoutId);
  }, []);

  const handleSave = useCallback(() => {
    if (selectedIds.length < 2 || selectedIds.length > 9) return;
    if (!layout) return;

    // Use the first selected picture's dimensions as the base,
    // scaled up for the collage grid. In a full implementation,
    // the collage canvas would render the combined image.
    const pic = pictures.find((p) => selectedIds.includes(p.blob));
    if (!pic) return;

    const targetLayout = layout.grid;
    const margin = 4;
    // Total collage size: each tile is the picture's natural size,
    // laid out in a grid with margins between them.
    // For simplicity, we compute total dimensions based on a target viewport.
    const viewportWidth = 400;
    const viewportHeight = 300;
    const totalWidth = viewportWidth + margin * (targetLayout[0] - 1);
    const totalHeight = viewportHeight + margin * (targetLayout[1] - 1);

    onSave('collage-placeholder', 'image/jpeg', totalWidth, totalHeight);
  }, [selectedIds, layout, onSave]);

  const handleCancel = useCallback(() => {
    onCancel();
  }, [onCancel]);

  // If fewer than 2 or more than 9 pictures are selected, disable saving
  const canSave = selectedIds.length >= 2 && selectedIds.length <= 9 && !!layout;

  return (
    <div>
      <h3>Create a Collage</h3>

      {/* Picture selection section */}
      <div>
        <p>Select 2–9 pictures to include in your collage:</p>
        <div style={{ display: 'grid', gap: 8, gridTemplateColumns: 'repeat(auto-fill, minmax(80px, 1))' }}>
          {pictures.map((pic) => (
            <div
              key={pic.blob}
              style={{
                border: selectedIds.includes(pic.blob) ? '2px solid plum' : '2px solid transparent',
                borderRadius: 4,
                padding: 4,
                cursor: 'pointer',
                background: 'transparent',
                transition: 'border-color 0.2s',
              }}
              onClick={() => {
                const newSelected = selectedIds.includes(pic.blob)
                  ? selectedIds.filter((id) => id !== pic.blob)
                  : [...selectedIds, pic.blob];
                handleSelectChange(newSelected);
              }}
            >
              <img
                src={pic.mime.startsWith('image/') ? pic.mime : ''}
                alt={pic.name || pic.blob.substring(0, 20)}
                style={{ width: '100%', height: '100%', objectFit: 'cover', borderRadius: 2 }}
                width={60}
                height={60}
              />
              <span style={{ fontSize: 10, color: 'plum' }}>✓</span>
            </div>
          ))}
        </div>
      </div>

      {/* Layout selection section */}
      <div>
        <p>Choose a layout:</p>
        <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
          {COLLAGE_LAYOUTS.map((l) => (
            <div
              key={l.id}
              style={{
                padding: 8,
                border: layoutId === l.id ? '2px solid plum' : '2px solid transparent',
                borderRadius: 4,
                cursor: 'pointer',
                background: 'rgba(255, 255, 255, 0.03)',
                transition: 'border-color 0.2s',
              }}
              onClick={() => handleLayoutChange(l.id)}
            >
              <span style={{ fontSize: 11, color: 'plum' }}>{l.name}</span>
            </div>
          ))}
        </div>
      </div>

      {/* Save / Cancel section */}
      <div style={{ marginTop: 16, display: 'flex', gap: 8 }}>
        <button
          onClick={handleCancel}
          style={{
            padding: '8px 16px',
            background: 'transparent',
            border: '1px solid plum',
            color: 'plum',
            borderRadius: 4,
            cursor: 'pointer',
            fontFamily: 'inherit',
          }}
        >
          Cancel
        </button>
        <button
          onClick={handleSave}
          disabled={!canSave}
          style={{
            padding: '8px 16px',
            background: canSave ? 'plum' : 'transparent',
            color: 'white',
            border: 'none',
            borderRadius: 4,
            cursor: canSave ? 'pointer' : 'default',
            fontFamily: 'inherit',
          }}
        >
          Save Collage
        </button>
      </div>
    </div>
  );
}