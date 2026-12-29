/**
 * Couple face profiles: one sealed record per spouse holding references to
 * 1-4 encrypted photos (from the private gallery or chosen from this phone).
 * Kept under 16 KB sealed, encrypted on this phone, never leaving as
 * plaintext. Either spouse can refresh either profile; both profiles ready
 * means Beloved clips can use them as face references.
 */
import { useEffect, useRef, useState } from 'react';
import { Check, Crop, Image, ImageMinus, ImagePlus, Loader2, Plus, Smartphone, User, X, Users2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../../../services/api';
import { isSealedMessage, type PrivateVault } from '../../../lib/privateChatCrypto';
import { MAX_PICTURE_BYTES, pictureType } from '../../../lib/galleryImport';
import { cropFaceSquare, faceCropRect } from '../../../lib/faceCrop';
import { pickerDone, pickerOpening } from '../../../lib/privateChatSession';
import { noSave, usePrivatePicture } from '../usePrivatePicture';
import type { TalkMessage } from '../chatModel';
import {
  buildGallery,
  galleryMembership,
  inGallery,
  shownPicture,
  type Opened,
  type OpenedEntry,
} from '../privateGalleryModel';
import { currentEdits, withEdits } from '../privateGalleryEdits';
import { MAX_FACE_PHOTOS, type FacePhoto, type FaceRecord } from '../../../lib/beloved/records';
import { Card } from './BelovedUi';
import type { BelovedData } from './useBeloved';

/** The gateway answers at most this many messages a page; the gallery reads one page. */
const GALLERY_HISTORY = 200;

function detailMessages(response: unknown): TalkMessage[] {
  const detail = (response as { detail?: { messages?: unknown } } | undefined)?.detail;
  return Array.isArray(detail?.messages) ? (detail.messages as TalkMessage[]) : [];
}

/** One gallery photo offered for a face profile, opened on this phone. */
interface GalleryPhoto {
  id: string;
  blob: string;
  mime: string;
  name: string;
}

/** One photo chosen from the phone, kept in memory until the profile is saved. */
interface PhoneFacePhoto {
  key: string;
  file: File;
  url: string;
  mime: string;
  name: string;
}

/** A source photo being cropped to the face before saving. */
interface CropTarget {
  key: string;
  name: string;
  mime: string;
  blob?: string;
  url?: string;
}

/** The cropped square kept in memory until the face profile is saved. */
interface CroppedFacePhoto {
  bytes: Uint8Array<ArrayBuffer>;
  url: string;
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
  croppedUrl,
  onToggle,
  onCrop,
}: {
  token: string;
  vault: PrivateVault;
  blob: string;
  mime: string;
  name: string;
  selected: boolean;
  croppedUrl?: string;
  onToggle: (blob: string) => void;
  onCrop: (target: CropTarget) => void;
}) {
  const { url, failed } = usePrivatePicture(token, blob, mime, vault, true);
  const shown = croppedUrl || url;
  return (
    <div className="w-24 shrink-0" data-testid="face-picker-photo-tile">
      <button
        type="button"
        aria-pressed={selected}
        onClick={() => onToggle(blob)}
        data-testid="face-picker-photo"
        className={`relative block w-full group ${selected ? 'ring-2 ring-rose-500 rounded-2xl' : ''}`}
      >
        <div className="h-24 w-24 rounded-2xl overflow-hidden bg-white/5 border border-white/10">
          {shown ? (
            <img src={shown} alt={name} {...noSave} className="h-full w-full object-cover" />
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
      <button
        type="button"
        onClick={() => onCrop({ key: blob, name, mime, blob })}
        data-testid="face-picker-crop"
        aria-label={`Crop face from ${name}`}
        className="mt-1 flex min-h-9 w-full items-center justify-center gap-1 rounded-lg bg-white/[0.06] px-1 text-xs font-semibold text-slate-200 hover:bg-white/10"
      >
        <Crop size={12} aria-hidden /> {croppedUrl ? 'Recrop' : 'Crop'}
      </button>
    </div>
  );
}

/** A single phone photo tile in the face-profile picker. */
function PhonePhotoTile({
  photo,
  selected,
  croppedUrl,
  onToggle,
  onCrop,
}: {
  photo: PhoneFacePhoto;
  selected: boolean;
  croppedUrl?: string;
  onToggle: (key: string) => void;
  onCrop: (target: CropTarget) => void;
}) {
  const [failed, setFailed] = useState(false);
  const shown = croppedUrl || photo.url;
  return (
    <div className="w-24 shrink-0" data-testid="face-picker-phone-photo-tile">
      <button
        type="button"
        aria-pressed={selected}
        onClick={() => onToggle(photo.key)}
        data-testid="face-picker-phone-photo"
        className={`relative block w-full group ${selected ? 'ring-2 ring-rose-500 rounded-2xl' : ''}`}
      >
        <div className="h-24 w-24 rounded-2xl overflow-hidden bg-white/5 border border-white/10">
          {failed && !croppedUrl ? (
            <div className="h-full w-full flex items-center justify-center">
              <ImageMinus size={18} className="text-slate-500" aria-hidden />
            </div>
          ) : (
            <img
              src={shown}
              alt={photo.name}
              {...noSave}
              onError={() => setFailed(true)}
              className="h-full w-full object-cover"
            />
          )}
        </div>
        <span className="absolute -top-2 -right-2 flex h-6 w-6 items-center justify-center rounded-full bg-rose-600 text-white text-xs font-bold opacity-0 group-hover:opacity-100">
          {selected ? <Check size={12} aria-hidden /> : <Plus size={12} aria-hidden />}
        </span>
        <span className="mt-1 block text-center text-xs text-slate-300 truncate" title={photo.name}>
          {photo.name}
        </span>
      </button>
      <button
        type="button"
        onClick={() => onCrop({ key: photo.key, name: photo.name, mime: photo.mime, url: photo.url })}
        data-testid="face-picker-crop"
        aria-label={`Crop face from ${photo.name}`}
        className="mt-1 flex min-h-9 w-full items-center justify-center gap-1 rounded-lg bg-white/[0.06] px-1 text-xs font-semibold text-slate-200 hover:bg-white/10"
      >
        <Crop size={12} aria-hidden /> {croppedUrl ? 'Recrop' : 'Crop'}
      </button>
    </div>
  );
}

/** Crop a photo to just the face before saving it to a face profile. */
function FaceCropDialog({
  token,
  vault,
  target,
  onCancel,
  onApply,
}: {
  token: string;
  vault: PrivateVault;
  target: CropTarget;
  onCancel: () => void;
  onApply: (bytes: Uint8Array<ArrayBuffer>) => void;
}) {
  const [sourceUrl, setSourceUrl] = useState('');
  const [loading, setLoading] = useState(true);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState('');
  const [zoom, setZoom] = useState(1);
  const [panX, setPanX] = useState(0);
  const [panY, setPanY] = useState(0);
  const [applying, setApplying] = useState(false);
  const imageRef = useRef<HTMLImageElement>(null);
  const previewRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    let live = true;
    let owned = '';
    void (async () => {
      try {
        if (target.url) {
          if (live) setSourceUrl(target.url);
          return;
        }
        if (!target.blob) throw new Error('Photo unavailable.');
        const url = await vault.pictureUrl(await api.getPrivateBlob(token, target.blob), target.mime);
        if (!live) {
          vault.revoke(url);
          return;
        }
        owned = url;
        setSourceUrl(url);
      } catch (err) {
        if (live) {
          setLoading(false);
          setError(err instanceof Error ? err.message : 'Could not open the photo.');
        }
      }
    })();
    return () => {
      live = false;
      if (owned) vault.revoke(owned);
    };
  }, [target, token, vault]);

  useEffect(() => {
    const image = imageRef.current;
    const canvas = previewRef.current;
    if (!image || !canvas || !ready || !image.naturalWidth || !image.naturalHeight) return;
    if (typeof canvas.getContext !== 'function') return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    const rect = faceCropRect(image.naturalWidth, image.naturalHeight, zoom, panX, panY);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(image, rect.sx, rect.sy, rect.side, rect.side, 0, 0, canvas.width, canvas.height);
  }, [ready, sourceUrl, zoom, panX, panY]);

  const apply = async () => {
    if (!ready || applying) return;
    setApplying(true);
    setError('');
    try {
      const image = imageRef.current;
      if (!image || !image.naturalWidth || !image.naturalHeight) throw new Error('The photo is not ready yet.');
      const bytes = await cropFaceSquare(image, image.naturalWidth, image.naturalHeight, { zoom, panX, panY });
      onApply(bytes);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not crop the photo.');
    } finally {
      setApplying(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[95] flex items-end justify-center bg-black/70 sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label="Crop face photo"
      data-testid="face-crop-dialog"
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void apply();
        }}
        className="flex max-h-[92dvh] w-full max-w-md flex-col overflow-hidden rounded-t-3xl border border-rose-300/15 bg-[var(--ht-surface)] sm:rounded-3xl"
      >
        <div className="flex shrink-0 items-center gap-2 border-b border-white/5 px-3 py-2">
          <h3 className="min-w-0 flex-1 font-serif text-base font-semibold text-[var(--site-text)]">Crop face</h3>
          <button type="button" onClick={onCancel} aria-label="Close crop" className="flex h-11 w-11 items-center justify-center rounded-xl text-slate-300 hover:bg-white/10">
            <X size={18} />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-4">
          <p className="mb-3 text-xs text-slate-400">
            Zoom and move until only the face is inside the square. The original photo stays untouched.
          </p>
          {sourceUrl && (
            <img
              ref={imageRef}
              src={sourceUrl}
              alt=""
              {...noSave}
              className="hidden"
              data-testid="face-crop-image"
              onLoad={() => {
                setReady(true);
                setLoading(false);
              }}
              onError={() => {
                setError('Could not open the photo.');
                setLoading(false);
              }}
            />
          )}
          {loading && !error && (
            <p className="flex min-h-40 items-center justify-center text-sm text-slate-400">
              <Loader2 size={16} className="animate-spin mr-2" /> Opening photo...
            </p>
          )}
          {error && <p role="alert" className="mb-3 text-sm text-rose-200">{error}</p>}
          <div className={ready ? 'flex flex-col items-center gap-3' : 'hidden'}>
            <canvas
              ref={previewRef}
              width={320}
              height={320}
              className="h-64 w-64 rounded-2xl border border-white/10 bg-black"
              data-testid="face-crop-preview"
            />
            <label className="w-full text-xs text-slate-300">
              Zoom
              <input
                type="range"
                min={1}
                max={3}
                step={0.05}
                value={zoom}
                onChange={(event) => setZoom(Number(event.target.value))}
                aria-label="Crop zoom"
                data-testid="face-crop-zoom"
                className="mt-1 h-11 w-full accent-rose-500"
              />
            </label>
            <label className="w-full text-xs text-slate-300">
              Move sideways
              <input
                type="range"
                min={-1}
                max={1}
                step={0.05}
                value={panX}
                onChange={(event) => setPanX(Number(event.target.value))}
                aria-label="Crop horizontal position"
                data-testid="face-crop-x"
                className="mt-1 h-11 w-full accent-rose-500"
              />
            </label>
            <label className="w-full text-xs text-slate-300">
              Move up or down
              <input
                type="range"
                min={-1}
                max={1}
                step={0.05}
                value={panY}
                onChange={(event) => setPanY(Number(event.target.value))}
                aria-label="Crop vertical position"
                data-testid="face-crop-y"
                className="mt-1 h-11 w-full accent-rose-500"
              />
            </label>
          </div>
        </div>
        <div className="flex shrink-0 items-center justify-between gap-2 border-t border-white/5 px-3 py-2">
          <button
            type="button"
            onClick={onCancel}
            data-testid="face-crop-cancel"
            className="flex min-h-11 items-center gap-1.5 rounded-xl bg-white/[0.04] px-3 text-sm font-semibold text-slate-200 hover:bg-white/10"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => void apply()}
            disabled={!ready || applying}
            data-testid="face-crop-apply"
            className="flex min-h-11 items-center gap-1.5 rounded-xl bg-rose-600 px-3 text-sm font-semibold text-white hover:bg-rose-500 disabled:opacity-40"
          >
            {applying ? <Loader2 size={15} className="animate-spin motion-reduce:animate-none" aria-hidden /> : <Crop size={15} aria-hidden />}
            Use cropped photo
          </button>
        </div>
      </form>
    </div>
  );
}

/** Choose up to MAX_FACE_PHOTOS photos from the private gallery or this phone for one spouse's face profile. */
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
  onSave: (photos: FacePhoto[]) => void | Promise<void>;
}) {
  const [gallery, setGallery] = useState<GalleryPhoto[]>([]);
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<Set<string>>(new Set(photos.map((p) => p.blob)));
  const [saving, setSaving] = useState(false);
  const [source, setSource] = useState<'gallery' | 'phone'>('gallery');
  const [phonePhotos, setPhonePhotos] = useState<PhoneFacePhoto[]>([]);
  const phoneInputRef = useRef<HTMLInputElement>(null);
  const phoneSeq = useRef(0);
  const phoneUrls = useRef<Set<string>>(new Set());
  const cropUrls = useRef<Set<string>>(new Set());
  const [crops, setCrops] = useState<Record<string, CroppedFacePhoto>>({});
  const [cropTarget, setCropTarget] = useState<CropTarget | null>(null);

  useEffect(() => () => {
    for (const url of phoneUrls.current) URL.revokeObjectURL(url);
    phoneUrls.current.clear();
    for (const url of cropUrls.current) URL.revokeObjectURL(url);
    cropUrls.current.clear();
  }, []);

  useEffect(() => {
    let live = true;
    void (async () => {
      try {
        // Same source as the private gallery: pictures sent in the chat that
        // are in the gallery, plus pictures added straight to it. Reading only
        // the added entries would hide most of the couple's gallery.
        const [historyResult, entriesResult] = await Promise.allSettled([
          api.getPrivateMessages(token, GALLERY_HISTORY),
          api.getPrivateGallery(token),
        ]);
        if (historyResult.status === 'rejected' && entriesResult.status === 'rejected') {
          throw historyResult.reason;
        }
        const messages = historyResult.status === 'fulfilled' ? detailMessages(historyResult.value) : [];
        const openedMessages: Record<string, Opened> = {};
        await Promise.all(
          messages.map(async (message) => {
            if (typeof message.id !== 'number' || !isSealedMessage(message.message)) return;
            openedMessages[String(message.id)] =
              (await vault.open(message.message).catch(() => null)) ?? 'unreadable';
          }),
        );
        const openedEntries: OpenedEntry[] = [];
        if (entriesResult.status === 'fulfilled') {
          for (const entry of entriesResult.value.entries) {
            const payload = await vault.open(entry.sealed).catch(() => null);
            openedEntries.push({
              id: entry.id,
              at: entry.at,
              own: entry.own,
              byName: entry.by_name,
              ...(entry.generated ? { generated: true } : {}),
              payload: payload && typeof payload === 'object' ? (payload as OpenedEntry['payload']) : 'unreadable',
            });
          }
        }
        const everything = buildGallery(messages, openedMessages, new Set<string>(), openedEntries);
        const membership = galleryMembership(messages, openedMessages, openedEntries);
        const items = withEdits(inGallery(everything, membership.members), currentEdits(openedEntries));
        const found: GalleryPhoto[] = [];
        for (const item of items) {
          if (item.video || item.audio) continue;
          const picture = shownPicture(item);
          found.push({
            id: item.entryId ?? String(item.messageId),
            blob: picture.blob,
            mime: picture.mime,
            name: item.name || 'Photo',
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
  const savedOnly = photos.filter((p) => !gallery.some((g) => g.blob === p.blob));

  const toggle = (key: string) => {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else if (next.size < MAX_FACE_PHOTOS) next.add(key);
      return next;
    });
  };

  const openCrop = (target: CropTarget) => {
    if (!selected.has(target.key) && selected.size >= MAX_FACE_PHOTOS) {
      toast.error(`Choose up to ${MAX_FACE_PHOTOS} photos.`);
      return;
    }
    setCropTarget(target);
  };

  const applyCrop = (bytes: Uint8Array<ArrayBuffer>) => {
    if (!cropTarget) return;
    const url = URL.createObjectURL(new Blob([bytes], { type: 'image/jpeg' }));
    cropUrls.current.add(url);
    const previous = crops[cropTarget.key];
    if (previous) {
      cropUrls.current.delete(previous.url);
      URL.revokeObjectURL(previous.url);
    }
    setCrops((current) => ({
      ...current,
      [cropTarget.key]: { bytes, url, mime: 'image/jpeg', name: cropTarget.name },
    }));
    setSelected((current) => {
      if (current.has(cropTarget.key) || current.size >= MAX_FACE_PHOTOS) return current;
      const next = new Set(current);
      next.add(cropTarget.key);
      return next;
    });
    setCropTarget(null);
  };

  const choosePhone = () => {
    pickerOpening(token);
    phoneInputRef.current?.click();
  };

  const onPhoneFiles = (files: FileList | null) => {
    pickerDone(token);
    const picked = Array.from(files ?? []);
    if (!picked.length) return;
    const room = MAX_FACE_PHOTOS - selected.size;
    if (room <= 0) {
      toast.error(`Choose up to ${MAX_FACE_PHOTOS} photos.`);
      return;
    }
    const added: PhoneFacePhoto[] = [];
    let overflowed = false;
    for (const file of picked) {
      if (added.length >= room) {
        overflowed = true;
        break;
      }
      const mime = pictureType(file.name, file.type);
      if (!mime) {
        toast.error(`${file.name || 'That file'} is not a photo this picker can use.`);
        continue;
      }
      if (file.size > MAX_PICTURE_BYTES) {
        toast.error(`${file.name || 'That photo'} is larger than 25 MB.`);
        continue;
      }
      const key = `phone:${phoneSeq.current++}`;
      const url = URL.createObjectURL(file);
      phoneUrls.current.add(url);
      added.push({ key, file, url, mime, name: file.name || 'Photo' });
    }
    if (overflowed) toast.error(`Choose up to ${MAX_FACE_PHOTOS} photos.`);
    if (!added.length) return;
    setPhonePhotos((current) => [...current, ...added]);
    setSelected((current) => {
      const next = new Set(current);
      for (const photo of added) {
        if (next.size < MAX_FACE_PHOTOS) next.add(photo.key);
      }
      return next;
    });
  };

  const save = async () => {
    if (!ready) return;
    setSaving(true);
    const uploaded: string[] = [];
    try {
      const next: FacePhoto[] = [];
      for (const key of selected) {
        const cropped = crops[key];
        if (cropped) {
          const plain = new Uint8Array(cropped.bytes);
          let sealed: Uint8Array<ArrayBuffer>;
          try {
            sealed = await vault.encrypt(plain);
          } finally {
            plain.fill(0);
          }
          const { id } = await api.uploadPrivateBlob(token, sealed);
          uploaded.push(id);
          next.push({ blob: id, mime: cropped.mime, name: cropped.name });
          continue;
        }
        if (key.startsWith('phone:')) {
          const phone = phonePhotos.find((p) => p.key === key);
          if (!phone) continue;
          const plain = new Uint8Array(await phone.file.arrayBuffer());
          let sealed: Uint8Array<ArrayBuffer>;
          try {
            sealed = await vault.encrypt(plain);
          } finally {
            plain.fill(0);
          }
          const { id } = await api.uploadPrivateBlob(token, sealed);
          uploaded.push(id);
          next.push({ blob: id, mime: phone.mime, name: phone.name });
          continue;
        }
        const g = gallery.find((g) => g.blob === key);
        if (g) {
          next.push({ blob: g.blob, mime: g.mime, ...(g.name ? { name: g.name } : {}) });
          continue;
        }
        const existing = photos.find((p) => p.blob === key);
        if (existing) next.push({ ...existing });
      }
      if (!next.length || next.length > MAX_FACE_PHOTOS) throw new Error(`Choose 1 to ${MAX_FACE_PHOTOS} photos.`);
      await onSave(next);
      onClose();
    } catch (error) {
      for (const id of uploaded) await api.deletePrivateBlob(token, id).catch(() => {});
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
            Pick up to {MAX_FACE_PHOTOS} photos for {whoName} from the private gallery or this phone. You can crop each photo to the face before saving; the original stays untouched. They stay encrypted and are only used to keep faces consistent in clips you make together.
          </p>
          <div className="mb-3 flex flex-wrap gap-2" role="tablist" aria-label="Photo source" data-testid="face-picker-sources">
            <button
              type="button"
              role="tab"
              aria-selected={source === 'gallery'}
              onClick={() => setSource('gallery')}
              data-testid="face-picker-source-gallery"
              className={`flex min-h-11 items-center gap-1.5 rounded-xl px-3 text-sm font-semibold transition ${
                source === 'gallery' ? 'bg-rose-600 text-white' : 'bg-white/[0.06] text-slate-200 hover:bg-white/10'
              }`}
            >
              <Image size={15} aria-hidden /> Private Gallery
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={source === 'phone'}
              onClick={() => setSource('phone')}
              data-testid="face-picker-source-phone"
              className={`flex min-h-11 items-center gap-1.5 rounded-xl px-3 text-sm font-semibold transition ${
                source === 'phone' ? 'bg-rose-600 text-white' : 'bg-white/[0.06] text-slate-200 hover:bg-white/10'
              }`}
            >
              <Smartphone size={15} aria-hidden /> Phone photos
            </button>
          </div>
          {source === 'gallery' ? (
            loading ? (
              <p className="flex min-h-40 items-center justify-center text-sm text-slate-400">
                <Loader2 size={16} className="animate-spin mr-2" /> Loading gallery...
              </p>
            ) : gallery.length === 0 && savedOnly.length === 0 ? (
              <p className="text-center py-8 text-sm text-slate-400">
                No gallery photos yet. Switch to Phone photos or add pictures to the gallery first.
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
                      croppedUrl={crops[photo.blob]?.url}
                      onToggle={toggle}
                      onCrop={openCrop}
                    />
                  );
                })}
                {savedOnly.map((photo) => (
                  <FacePhotoTile
                    key={`saved-${photo.blob}`}
                    token={token}
                    vault={vault}
                    blob={photo.blob}
                    mime={photo.mime}
                    name={photo.name || 'Photo'}
                    selected={selected.has(photo.blob)}
                    croppedUrl={crops[photo.blob]?.url}
                    onToggle={toggle}
                    onCrop={openCrop}
                  />
                ))}
              </div>
            )
          ) : (
            <>
              <input
                ref={phoneInputRef}
                type="file"
                accept="image/*"
                multiple
                className="hidden"
                data-testid="face-picker-phone-input"
                onChange={(event) => {
                  const files = event.target.files;
                  onPhoneFiles(files);
                  event.target.value = '';
                }}
              />
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={choosePhone}
                  disabled={selected.size >= MAX_FACE_PHOTOS || saving}
                  data-testid="face-picker-phone-choose"
                  className="flex min-h-11 items-center gap-1.5 rounded-xl bg-rose-600 px-3 text-sm font-semibold text-white hover:bg-rose-500 disabled:opacity-40"
                >
                  <Smartphone size={15} aria-hidden /> Choose phone photos
                </button>
                <span className="text-xs text-slate-400">
                  {selected.size >= MAX_FACE_PHOTOS
                    ? `${MAX_FACE_PHOTOS} of ${MAX_FACE_PHOTOS} chosen. Remove one to add another.`
                    : `Up to ${MAX_FACE_PHOTOS} photos in total.`}
                </span>
              </div>
              {phonePhotos.length === 0 ? (
                <p className="text-center py-8 text-sm text-slate-400">
                  No phone photos chosen yet. They are encrypted before saving and only used for face consistency.
                </p>
              ) : (
                <div className="grid gap-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5" data-testid="face-picker-phone-grid">
                  {phonePhotos.map((photo) => (
                    <PhonePhotoTile
                      key={photo.key}
                      photo={photo}
                      selected={selected.has(photo.key)}
                      croppedUrl={crops[photo.key]?.url}
                      onToggle={toggle}
                      onCrop={openCrop}
                    />
                  ))}
                </div>
              )}
            </>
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
      {cropTarget && (
        <FaceCropDialog
          key={cropTarget.key}
          token={token}
          vault={vault}
          target={cropTarget}
          onCancel={() => setCropTarget(null)}
          onApply={applyCrop}
        />
      )}
    </div>
  );
}

/** The face-profiles card on the Beloved home tab ("Us"). */
export function FaceProfiles({ data, token, vault }: { data: BelovedData; token: string; vault: PrivateVault }) {
  const couple = data.couple;
  const faces = data.view.faces ?? {};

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
    const record: FaceRecord = { b: 'face', who, photos: next };
    await data.save('face', record);
    toast.success('Face profile saved.');
  };

  return (
    <section className="mt-4" data-testid="beloved-face-profiles">
      <Card testId="beloved-face-profiles-card">
        <div className="flex items-center gap-2 mb-3">
          <Users2 size={17} className="text-rose-300" aria-hidden />
          <span className="font-serif text-base font-semibold text-[var(--site-text)]">Face profiles</span>
        </div>
        <p className="mb-4 text-sm text-[var(--site-text-muted)]" data-testid="beloved-face-profiles-subtitle">
          A few photos from your private gallery or phone keep faces consistent in the clips you make together. Only the two of you can see them.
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
            onSave={(next) => saveProfile(picking.who, next)}
          />
        )}
      </Card>
    </section>
  );
}
