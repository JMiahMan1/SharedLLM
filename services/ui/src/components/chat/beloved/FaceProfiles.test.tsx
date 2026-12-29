import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { FaceProfiles } from './FaceProfiles';
import type { BelovedData } from './useBeloved';
import type { PrivateVault } from '../../../lib/privateChatCrypto';
import type { FacePhoto } from '../../../lib/beloved/records';

const getPrivateGallery = vi.hoisted(() => vi.fn());
const getPrivateMessages = vi.hoisted(() => vi.fn());
const uploadPrivateBlob = vi.hoisted(() => vi.fn());
const deletePrivateBlob = vi.hoisted(() => vi.fn());
const pickerOpening = vi.hoisted(() => vi.fn());
const pickerDone = vi.hoisted(() => vi.fn());
const cropFaceSquareMock = vi.hoisted(() => vi.fn());

vi.mock('../../../services/api', () => ({
  api: {
    getPrivateGallery,
    getPrivateMessages,
    uploadPrivateBlob,
    deletePrivateBlob,
  },
}));

vi.mock('../../../lib/privateChatSession', () => ({
  pickerOpening,
  pickerDone,
}));

vi.mock('../../../lib/faceCrop', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return { ...actual, cropFaceSquare: cropFaceSquareMock };
});

vi.mock('../usePrivatePicture', () => ({
  noSave: {},
  usePrivatePicture: () => ({ url: 'blob:gallery-photo', failed: false }),
}));

const GALLERY_BLOB = 'a'.repeat(32);
const PHONE_BLOB = 'b'.repeat(32);
const SAVED_PHONE_BLOB = 'c'.repeat(32);
const CHAT_GALLERY_BLOB = 'd'.repeat(32);
const SEALED_MESSAGE = '🔒 Encrypted message\n\n```jarvis-envelope\n{"kind":"sealed","title":"Encrypted message","v":1,"iv":"a","ct":"b"}\n```jarvis-envelope';

function dataWith(photosByWho: Record<string, FacePhoto[]> = {}) {
  const save = vi.fn(async (kind: string, record: unknown) => {
    void kind;
    void record;
    return { notified: false };
  });
  const data = {
    token: 'room one',
    loading: false,
    error: null,
    me: 'alex',
    couple: [
      { username: 'alex', display_name: 'Alex', me: true, avatar: null },
      { username: 'sam', display_name: 'Sam', me: false, avatar: null },
    ],
    family: [],
    view: {
      faces: Object.fromEntries(
        Object.entries(photosByWho).map(([who, photos]) => [
          who,
          { id: `face-${who}`, kind: 'face', at: 1, updatedAt: 1, by: who, own: true, byName: 'Alex', record: { b: 'face', who, photos } },
        ]),
      ),
    },
    activity: [],
    prefs: {},
    setPrefs: vi.fn(),
    save,
    sendHeart: vi.fn(),
    remove: vi.fn(),
    refresh: vi.fn(),
  } as unknown as BelovedData;
  return { data, save };
}

function makeVault() {
  const encrypt = vi.fn(async (plain: Uint8Array<ArrayBuffer>) => {
    const sealed = plain.slice();
    return sealed;
  });
  const open = vi.fn(async () => ({ t: 'added', blob: GALLERY_BLOB, mime: 'image/jpeg', name: 'Gallery photo', added_at: 1 }));
  const openRecord = vi.fn(async () => ({ t: 'added', blob: GALLERY_BLOB, mime: 'image/jpeg', name: 'Gallery photo', added_at: 1 }));
  return { vault: { encrypt, open, openRecord } as unknown as PrivateVault, encrypt, open, openRecord };
}

beforeEach(() => {
  getPrivateGallery.mockReset();
  getPrivateMessages.mockReset();
  getPrivateMessages.mockResolvedValue({ detail: { messages: [] } });
  uploadPrivateBlob.mockReset();
  deletePrivateBlob.mockReset();
  pickerOpening.mockReset();
  pickerDone.mockReset();
  cropFaceSquareMock.mockReset();
  cropFaceSquareMock.mockResolvedValue(new Uint8Array([9, 8, 7]));
  URL.createObjectURL = vi.fn(() => 'blob:phone-preview');
  URL.revokeObjectURL = vi.fn();
});

describe('FaceProfiles picker sources', () => {
  it('defaults to the private gallery and can choose phone photos which are encrypted before upload', async () => {
    getPrivateGallery.mockResolvedValue({
      entries: [{ id: 'entry-1', at: 1, own: true, by_name: 'Alex', sealed: 'sealed-1' }],
    });
    uploadPrivateBlob.mockResolvedValue({ id: PHONE_BLOB });
    deletePrivateBlob.mockResolvedValue(undefined);
    const { data, save } = dataWith();
    const { vault, encrypt } = makeVault();

    render(<FaceProfiles data={data} token="room one" vault={vault} />);
    fireEvent.click(screen.getByTestId('beloved-face-profile-alex'));

    await waitFor(() => expect(screen.getByTestId('face-picker-grid')).toBeInTheDocument());
    expect(screen.getByTestId('face-picker-source-gallery')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByTestId('face-picker-source-phone')).toHaveAttribute('aria-selected', 'false');
    expect(screen.getAllByTestId('face-picker-photo')).toHaveLength(1);

    fireEvent.click(screen.getByTestId('face-picker-source-phone'));
    expect(screen.getByTestId('face-picker-source-phone')).toHaveAttribute('aria-selected', 'true');
    fireEvent.click(screen.getByTestId('face-picker-phone-choose'));
    expect(pickerOpening).toHaveBeenCalledWith('room one');

    const file = new File(['phone photo bytes'], 'phone.jpg', { type: 'image/jpeg' });
    fireEvent.change(screen.getByTestId('face-picker-phone-input'), { target: { files: [file] } });
    expect(pickerDone).toHaveBeenCalledWith('room one');
    await waitFor(() => expect(screen.getByTestId('face-picker-phone-photo')).toHaveAttribute('aria-pressed', 'true'));

    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(save).toHaveBeenCalledWith('face', expect.objectContaining({ b: 'face', who: 'alex' })));
    expect(encrypt).toHaveBeenCalledTimes(1);
    expect(uploadPrivateBlob).toHaveBeenCalledWith('room one', expect.any(Uint8Array));
    expect(deletePrivateBlob).not.toHaveBeenCalled();
    expect(save.mock.calls[0][1]).toEqual({
      b: 'face',
      who: 'alex',
      photos: [{ blob: PHONE_BLOB, mime: 'image/jpeg', name: 'phone.jpg' }],
    });
    await waitFor(() => expect(screen.queryByTestId('face-picker')).not.toBeInTheDocument());
  });

  it('includes photos sent in the chat that are in the private gallery', async () => {
    getPrivateGallery.mockResolvedValue({ entries: [] });
    getPrivateMessages.mockResolvedValue({
      detail: {
        messages: [
          {
            id: 7,
            actor_type: 'users',
            actor_id: 'sam',
            actor_display_name: 'Sam',
            timestamp: 100,
            message: SEALED_MESSAGE,
          },
        ],
      },
    });
    const { data, save } = dataWith();
    const encrypt = vi.fn(async (plain: Uint8Array<ArrayBuffer>) => plain.slice());
    const open = vi.fn(async () => ({ t: 'image', blob: CHAT_GALLERY_BLOB, mime: 'image/jpeg', name: 'Sent photo' }));
    const vault = { encrypt, open, openRecord: vi.fn() } as unknown as PrivateVault;

    render(<FaceProfiles data={data} token="room one" vault={vault} />);
    fireEvent.click(screen.getByTestId('beloved-face-profile-alex'));

    await waitFor(() => expect(screen.getAllByTestId('face-picker-photo')).toHaveLength(1));
    fireEvent.click(screen.getByTestId('face-picker-photo'));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(save.mock.calls[0][1]).toEqual({
      b: 'face',
      who: 'alex',
      photos: [{ blob: CHAT_GALLERY_BLOB, mime: 'image/jpeg', name: 'Sent photo' }],
    });
  });

  it('keeps saved phone-only photos and supports mixing them with gallery photos', async () => {
    getPrivateGallery.mockResolvedValue({
      entries: [{ id: 'entry-1', at: 1, own: true, by_name: 'Alex', sealed: 'sealed-1' }],
    });
    const { data, save } = dataWith({
      alex: [{ blob: SAVED_PHONE_BLOB, mime: 'image/png', name: 'Saved phone photo' }],
    });
    const { vault } = makeVault();

    render(<FaceProfiles data={data} token="room one" vault={vault} />);
    fireEvent.click(screen.getByTestId('beloved-face-profile-alex'));

    await waitFor(() => expect(screen.getAllByTestId('face-picker-photo')).toHaveLength(2));
    expect(screen.getByTestId('face-picker-source-gallery')).toHaveAttribute('aria-selected', 'true');
    // The saved phone photo starts selected; add the gallery photo too.
    fireEvent.click(screen.getAllByTestId('face-picker-photo')[0]);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(uploadPrivateBlob).not.toHaveBeenCalled();
    expect(save.mock.calls[0][1]).toEqual({
      b: 'face',
      who: 'alex',
      photos: [
        { blob: SAVED_PHONE_BLOB, mime: 'image/png', name: 'Saved phone photo' },
        { blob: GALLERY_BLOB, mime: 'image/jpeg', name: 'Gallery photo' },
      ],
    });
  });

  it('cleans up an uploaded phone blob if saving the record fails', async () => {
    getPrivateGallery.mockResolvedValue({ entries: [] });
    uploadPrivateBlob.mockResolvedValue({ id: PHONE_BLOB });
    deletePrivateBlob.mockResolvedValue(undefined);
    const { data, save } = dataWith();
    save.mockRejectedValue(new Error('could not save'));
    const { vault } = makeVault();

    render(<FaceProfiles data={data} token="room one" vault={vault} />);
    fireEvent.click(screen.getByTestId('beloved-face-profile-alex'));
    await waitFor(() => expect(screen.queryByText(/Loading gallery/)).not.toBeInTheDocument());
    fireEvent.click(screen.getByTestId('face-picker-source-phone'));
    const file = new File(['phone photo bytes'], 'phone.jpg', { type: 'image/jpeg' });
    fireEvent.change(screen.getByTestId('face-picker-phone-input'), { target: { files: [file] } });
    await waitFor(() => expect(screen.getByTestId('face-picker-phone-photo')).toHaveAttribute('aria-pressed', 'true'));

    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(deletePrivateBlob).toHaveBeenCalledWith('room one', PHONE_BLOB));
    expect(screen.getByTestId('face-picker')).toBeInTheDocument();
  });

  it('crops a chosen phone photo to the face and saves the cropped copy encrypted', async () => {
    getPrivateGallery.mockResolvedValue({ entries: [] });
    uploadPrivateBlob.mockResolvedValue({ id: PHONE_BLOB });
    deletePrivateBlob.mockResolvedValue(undefined);
    const { data, save } = dataWith();
    const { vault, encrypt } = makeVault();
    let encryptedBytes: number[] = [];
    encrypt.mockImplementation(async (plain: Uint8Array<ArrayBuffer>) => {
      encryptedBytes = Array.from(plain);
      return plain.slice();
    });

    render(<FaceProfiles data={data} token="room one" vault={vault} />);
    fireEvent.click(screen.getByTestId('beloved-face-profile-alex'));
    await waitFor(() => expect(screen.queryByText(/Loading gallery/)).not.toBeInTheDocument());
    fireEvent.click(screen.getByTestId('face-picker-source-phone'));
    const file = new File(['phone photo bytes'], 'phone.jpg', { type: 'image/jpeg' });
    fireEvent.change(screen.getByTestId('face-picker-phone-input'), { target: { files: [file] } });
    await waitFor(() => expect(screen.getByTestId('face-picker-crop')).toBeInTheDocument());

    fireEvent.click(screen.getByTestId('face-picker-crop'));
    expect(screen.getByTestId('face-crop-dialog')).toBeInTheDocument();
    const image = screen.getByTestId('face-crop-image');
    Object.defineProperty(image, 'naturalWidth', { value: 800, configurable: true });
    Object.defineProperty(image, 'naturalHeight', { value: 600, configurable: true });
    fireEvent.load(image);
    await waitFor(() => expect(screen.getByTestId('face-crop-apply')).toBeEnabled());
    fireEvent.change(screen.getByTestId('face-crop-zoom'), { target: { value: '2' } });
    fireEvent.change(screen.getByTestId('face-crop-x'), { target: { value: '0.5' } });
    fireEvent.click(screen.getByTestId('face-crop-apply'));
    await waitFor(() => expect(screen.queryByTestId('face-crop-dialog')).not.toBeInTheDocument());

    expect(cropFaceSquareMock).toHaveBeenCalledWith(
      image,
      800,
      600,
      expect.objectContaining({ zoom: 2, panX: 0.5 }),
    );
    expect(screen.getByTestId('face-picker-phone-photo')).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(save).toHaveBeenCalled());
    expect(encryptedBytes).toEqual([9, 8, 7]);
    expect(encrypt).toHaveBeenCalledTimes(1);
    expect(uploadPrivateBlob).toHaveBeenCalledWith('room one', expect.any(Uint8Array));
    expect(save.mock.calls[0][1]).toEqual({
      b: 'face',
      who: 'alex',
      photos: [{ blob: PHONE_BLOB, mime: 'image/jpeg', name: 'phone.jpg' }],
    });
  });
});
