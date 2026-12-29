/**
 * Couple face profiles: one sealed record per spouse holding references to
 * 1-4 of their gallery photos. Kept under 16 KB sealed, encrypted on this
 * phone, never leaving as plaintext. Either spouse can refresh either
 * profile; both profiles ready means Beloved clips can use them as face
 * references.
 */
import { useEffect, useState } from 'react';
import { Check, Image, ImageMinus, ImagePlus, Loader2, Plus, User, X, Users2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../../services/api';
import type { PrivateVault } from '../../../lib/privateChatCrypto';
import { noSave, usePrivatePicture } from '../usePrivatePicture';
import { MAX_FACE_PHOTOS, type FacePhoto, type FaceRecord } from '../../../lib/beloved/records';
import { Card } from './BelovedUi';
import type { BelovedData } from './useBeloved';

/** One gallery photo offered for a face profile, opened on this phone. */
interface GalleryPhoto {
  id: string;
  blob: string;
  mime: string;
  name: string;
}

/** A single gallery photo tile in the face-profile picker. */
function FacePhotoTile({
  token,
  vault,
  blob,
  mime,
  name,
  selected,
  onToggle,
}: {
  token: string;
  vault: PrivateVault;
  blob: string;
  mime: string;
  name: string;
  selected: boolean;
  onToggle: (blob: string) => void;
}) {
  const { url, failed } = usePrivatePicture(token, blob, mime, vault, true);
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={() => onToggle(blob)}
      data-testid="face-picker-photo"
      className={`relative shrink-0 group ${selected ? 'ring-2 ring-rose-500' : ''}`}
    >
      <div className="h-24 w-24 rounded-2xl overflow-hidden bg-white/5 border border-white/10">
        {url ? (
          <img src={url} alt={name} {...noSave} className="h-full w-full object-cover" />
        ) : (
          <div className="h-full w-full flex items-center justify-center">
            {failed ? (
              <ImageMinus size={18} className="text-slate-500" aria-hidden />
            ) : (
              <Image size={18} className="text-slate-400 animate-pulse" aria-hidden />
            )}
          </div>
        )}
      </div>
      <span className="absolute -top-2 -right-2 flex h-6 w-6 items-center justify-center rounded-full bg-rose-600 text-white text-xs font-bold opacity-0 group-hover:opacity-100">
        {selected ? <Check size={12} aria-hidden /> : <Plus size={12} aria-hidden />}
      </span>
      <span className="mt-1 block text-center text-xs text-slate-300 truncate" title={name}>
        {name}
      </span>
    </button>
  );
}

/** Choose up to MAX_FACE_PHOTOS gallery photos for one spouse's face profile. */
function FaceProfilePicker({
  token,
  vault,
  whoName,
  photos,
  onClose,
  onSave,
}: {
  token: string;
  vault: PrivateVault;
  whoName: string;
  photos: FacePhoto[];
  onClose: () => void;
  onSave: (photos: FacePhoto[]) => void;
}) {
  const [gallery, setGallery] = useState<GalleryPhoto[]>([]);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<Set<string>>(new Set(photos.map((p) => p.blob)));
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let live = true;
    void (async () => {
      try {
        const res = await api.getPrivateGallery(token);
        const found: GalleryPhoto[] = [];
        for (const entry of res.entries) {
          const payload = await vault.openRecord(entry.sealed).catch(() => null);
          if (!payload || typeof payload !== 'object') continue;
          const p = payload as Record<string, unknown>;
          if (p.t !== 'image') continue;
          if (typeof p.blob !== 'string' || typeof p.mime !== 'string') continue;
          found.push({
            id: entry.id,
            blob: p.blob as string,
            mime: p.mime as string,
            name: (typeof p.name === 'string' && p.name) || 'Photo',
          });
        }
        if (live) setGallery(found);
      } catch {
        if (live) setGallery([]);
      } finally {
        if (live) setLoading(false);
      }
    })();
    return () => {
      live = false;
    };
  }, [token, vault]);

  const ready = selected.size > 0 && selected.size <= MAX_FACE_PHOTOS;

  const toggle = (blob: string) => {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(blob)) next.delete(blob);
      else if (next.size < MAX_FACE_PHOTOS) next.add(blob);
      return next;
    });
  };

  const save = async () => {
    if (!ready) return;
    setSaving(true);
    try {
      const next: FacePhoto[] = [];
      for (const blob of selected) {
        const g = gallery.find((g) => g.blob === blob);
        if (g) next.push({ blob: g.blob, mime: g.mime, ...(g.name ? { name: g.name } : {}) });
      }
      await onSave(next);
      onClose();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not save the face profile.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[90] flex items-end justify-center bg-black/60 sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label={`Face photos for ${whoName}`}
      data-testid="face-picker"
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
        className="flex max-h-[92dvh] w-full max-w-lg flex-col overflow-hidden rounded-t-3xl border border-rose-300/15 bg-[var(--ht-surface)] sm:rounded-3xl sm:max-w-2xl"
      >
        <div className="flex shrink-0 items-center gap-2 border-b border-white/5 px-3 py-2">
          <h3 className="min-w-0 flex-1 font-serif text-base font-semibold text-[var(--site-text)]">
            {whoName}'s face photos
          </h3>
          <button type="button" onClick={onClose} aria-label="Close" className="flex h-11 w-11 items-center justify-center rounded-xl text-slate-300 hover:bg-white/10">
            <X size={18} />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-4">
          <p className="text-xs text-slate-400 mb-3">
            Pick up to {MAX_FACE_PHOTOS} of {whoName}'s gallery photos. They stay encrypted on this phone and are only used to keep faces consistent in clips you make together.
          </p>
          {loading ? (
            <p className="flex min-h-40 items-center justify-center text-sm text-slate-400">
              <Loader2 size={16} className="animate-spin mr-2" /> Loading gallery...
            </p>
          ) : gallery.length === 0 ? (
            <p className="text-center py-8 text-sm text-slate-400">
              No gallery photos yet. Add some photos to the gallery first.
            </p>
          ) : (
            <div className="grid gap-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5" data-testid="face-picker-grid">
              {gallery.map((photo) => {
                const sel = selected.has(photo.blob);
                return (
                  <FacePhotoTile
                    key={photo.id}
                    token={token}
                    vault={vault}
                    blob={photo.blob}
                    mime={photo.mime}
                    name={photo.name}
                    selected={sel}
                    onToggle={toggle}
                  />
                );
              })}
            </div>
          )}
          <p className="mt-3 text-xs text-[var(--site-text-muted)]">
            {selected.size === 0 ? 'Choose photos.' : selected.size > MAX_FACE_PHOTOS ? `Too many: pick ${MAX_FACE_PHOTOS} or fewer.` : `${selected.size} of ${MAX_FACE_PHOTOS} chosen`}
          </p>
        </div>
        <div className="flex shrink-0 items-center justify-between border-t border-white/5 px-3 py-2 gap-2">
          <button
            type="button"
            onClick={onClose}
            className="flex min-h-11 items-center gap-1.5 rounded-xl bg-white/[0.04] px-3 text-sm font-semibold text-slate-200 hover:bg-white/10"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={!ready || saving}
            className="flex min-h-11 items-center gap-1.5 rounded-xl px-3 text-sm font-semibold transition disabled:opacity-40 ${
              ready ? 'bg-rose-600 text-white hover:bg-rose-500' : 'bg-white/10 text-slate-400'
            }"
          >
            {saving ? <Loader2 size={15} className="animate-spin motion-reduce:animate-none" aria-hidden /> : <Check size={15} aria-hidden />}
            Save
          </button>
        </div>
      </form>
    </div>
  );
}

/** The face-profiles card on the Beloved home tab ("Us"). */
export function FaceProfiles({ data, token, vault }: { data: BelovedData; token: string; vault: PrivateVault }) {
  const couple = data.couple;
  const faces = data.view.faces;

  const [picking, setPicking] = useState<{ who: string; whoName: string; photos: FacePhoto[] } | null>(null);

  const spouseFor = (who: string) => couple.find((p) => p.username === who);
  const photosFor = (who: string): FacePhoto[] => {
    const opened = faces[who];
    return opened ? [...opened.record.photos] : [];
  };

  const openPicker = (who: string) => {
    const member = spouseFor(who);
    if (!member) return;
    setPicking({ who, whoName: member.display_name, photos: photosFor(who) });
  };

  const saveProfile = async (who: string, next: FacePhoto[]) => {
    try {
      const record: FaceRecord = { b: 'face', who, photos: next };
      await data.save('face', record);
      toast.success('Face profile saved.');
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not save the face profile.');
    }
  };

  return (
    <section className="mt-4" data-testid="beloved-face-profiles">
      <Card testId="beloved-face-profiles-card">
        <div className="flex items-center gap-2 mb-3">
          <Users2 size={17} className="text-rose-300" aria-hidden />
          <span className="font-serif text-base font-semibold text-[var(--site-text)]">Face profiles</span>
        </div>
        <p className="mb-4 text-sm text-[var(--site-text-muted)]" data-testid="beloved-face-profiles-subtitle">
          A few of your gallery photos keep faces consistent in the clips you make together. Only the two of you can see them.
        </p>

        <div className="grid gap-3 sm:grid-cols-2" data-testid="beloved-face-profiles-grid">
          {couple.map((member) => {
            const photos = photosFor(member.username);
            const ready = photos.length > 0;
            return (
              <Card
                key={member.username}
                testId={`beloved-face-profile-${member.username}`}
                onClick={() => openPicker(member.username)}
              >
                <div className="flex items-center gap-2">
                  <User size={16} className="text-slate-400" aria-hidden />
                  <span className="font-semibold text-[var(--site-text)]">{member.display_name}</span>
                  {member.me && <span className="ml-auto text-xs text-[var(--site-accent-text)]">you</span>}
                </div>
                <div className="flex items-center gap-2">
                  {ready ? (
                    <>
                      <Image size={14} className="text-emerald-400" aria-hidden />
                      <span className="text-sm text-[var(--site-text)]">{photos.length} photo{photos.length === 1 ? '' : 's'}</span>
                    </>
                  ) : (
                    <>
                      <ImagePlus size={14} className="text-slate-500" aria-hidden />
                      <span className="text-sm text-[var(--site-text-muted)]">No photos yet</span>
                    </>
                  )}
                </div>
                <p className="mt-auto text-xs text-[var(--site-text-muted)] leading-relaxed">
                  {ready ? 'Tap to change the photos.' : `Add ${member.me ? 'your' : 'their'} face photos.`}
                </p>
              </Card>
            );
          })}
        </div>

        <p className="mt-3 text-xs text-[var(--site-text-muted)]" data-testid="beloved-face-profiles-hint">
          When both of you have a face profile, Beloved clips can use them as face references (the toggle is on by default).
        </p>

        {picking && (
          <FaceProfilePicker
            token={token}
            vault={vault}
            whoName={picking.whoName}
            photos={picking.photos}
            onClose={() => setPicking(null)}
            onSave={(next) => void saveProfile(picking.who, next)}
          />
        )}
      </Card>
    </section>
  );
}
