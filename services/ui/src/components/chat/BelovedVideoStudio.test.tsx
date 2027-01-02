import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { BelovedVideoStudio, type BelovedVideoDestination, type BelovedVideoPhoto, type BelovedVideoResult } from './BelovedVideoStudio';
import { clearAllVideoSessions, openVideoSession } from '../../lib/belovedVideoSession';
import { api } from '../../services/api';

const createVideoJob = vi.hoisted(() => vi.fn());
const suggestVideoPrompt = vi.hoisted(() => vi.fn());
const readClip = vi.hoisted(() => vi.fn());
const analyzeVideoPhotos = vi.hoisted(() => vi.fn());
const getVideoLoras = vi.hoisted(() => vi.fn());

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      createVideoJob,
      suggestVideoPrompt,
      analyzeVideoPhotos,
      getVideoLoras,
    },
  };
});
vi.mock('../../lib/privateVideoMedia', () => ({ readClip }));
vi.mock('../../lib/privateChatCrypto', () => ({
  fromBase64: (text: string) => new TextEncoder().encode(text),
}));

const LAKE = 'data:image/jpeg;base64,QUFB';
const HILL = 'data:image/jpeg;base64,QkJC';
const FIELD = 'data:image/jpeg;base64,REVG';
const photos: BelovedVideoPhoto[] = [
  { url: LAKE, name: 'At the lake' },
  { url: HILL, name: 'On the hill' },
];
const threePhotos: BelovedVideoPhoto[] = [...photos, { url: FIELD, name: 'In the field' }];
// One group per spouse: each a data URL the gateway forwards as base64.
const FACES = [[LAKE], [HILL]];

async function open(list: BelovedVideoPhoto[] = photos) {
  const onCancel = vi.fn();
  const onMake = vi.fn(async (_result: BelovedVideoResult, _dest: BelovedVideoDestination) => {
    void _result;
    void _dest;
  });
  render(<BelovedVideoStudio photos={list} faceProfiles={FACES} onCancel={onCancel} onMake={onMake} />);
  await waitFor(() => expect(screen.getByTestId('beloved-video-prompt')).toBeEnabled());
  fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Move naturally' } });
  await waitFor(() => expect(screen.getByTestId('beloved-video-make')).toBeEnabled());
  return { onCancel, onMake };
}

const videoDone = {
  status: 'SUCCESS',
  data: [{ b64_json: 'QUJD' }],
  mime: 'video/mp4',
};

describe('BelovedVideoStudio', () => {
  beforeEach(() => {
    clearAllVideoSessions();
    // The gateway answers with the mime of the format that was asked for.
    createVideoJob.mockReset().mockImplementation(async (payload: { output_format?: string }) => ({
      ...videoDone,
      mime: payload.output_format === 'gif' ? 'image/gif' : 'video/mp4',
    }));
    suggestVideoPrompt.mockReset();
    analyzeVideoPhotos.mockReset();
    analyzeVideoPhotos.mockResolvedValue({ status: 'SUCCESS', names: ['spouse1', 'spouse2'], cast: 'couple' });
    getVideoLoras.mockReset().mockResolvedValue({ status: 'SUCCESS', loras: [
      { name: 'kiss_addon', label: 'Warm Kiss', about: 'A gentle kiss.' },
      { name: 'motion_addon', label: 'Smooth Motion', about: 'Natural motion.' },
      { name: 'warm_addon', label: 'Warm Glow', about: 'Warmth.' },
      { name: 'studio_face_swap_ltx', label: 'Face swap', about: 'Keeps their faces.' },
    ] });
    readClip.mockReset().mockResolvedValue({ duration: 6, width: 64, height: 48, poster: new Uint8Array() });
    URL.createObjectURL = vi.fn(() => 'blob:clip');
    URL.revokeObjectURL = vi.fn();
  });

  it('asks for a reference clip and requires choosing gallery and/or chat before saving', async () => {
    const { onMake } = await open();
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'She waves and laughs' } });
    fireEvent.change(screen.getByTestId('beloved-video-length'), { target: { value: '8' } });
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(screen.getByTestId('beloved-video-preview')).toBeInTheDocument());
    expect(createVideoJob.mock.calls[0][0]).toEqual({
      mode: 'reference',
      prompt: 'She waves and laughs',
      output_format: 'video',
      duration_seconds: 8,
      frames: 193,
      size: '608x400',
      finish: 'smooth',
      ref_images: [LAKE, HILL],
      face_profiles: FACES,
      ephemeral: true,
    });
    expect(screen.getByTestId('beloved-video-preview').tagName).toBe('VIDEO');
    // Video preview has required attributes for inline playback and poster frame.
    expect(screen.getByTestId('beloved-video-preview')).toHaveAttribute('controls');
    expect(screen.getByTestId('beloved-video-preview')).toHaveAttribute('playsInline');
    expect(screen.getByTestId('beloved-video-preview')).toHaveAttribute('preload', 'metadata');
    // Poster is available from the clip metadata and rendered on the video preview.
    expect(screen.getByTestId('beloved-video-preview')).toHaveAttribute('poster');
    // Neither destination is selected automatically.
    expect(screen.getByTestId('beloved-video-dest-gallery')).not.toBeChecked();
    expect(screen.getByTestId('beloved-video-dest-chat')).not.toBeChecked();
    expect(screen.getByTestId('beloved-video-save')).toBeDisabled();
    expect(onMake).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('beloved-video-dest-gallery'));
    expect(screen.getByTestId('beloved-video-save')).toBeEnabled();
    expect(screen.getByTestId('beloved-video-save')).toHaveTextContent('Add to gallery');
    fireEvent.click(screen.getByTestId('beloved-video-save'));
    await waitFor(() => expect(onMake).toHaveBeenCalledTimes(1));
    expect(onMake.mock.calls[0][0]).toMatchObject({ kind: 'video', mime: 'video/mp4', duration: 6 });
    expect(onMake.mock.calls[0][1]).toEqual({ gallery: true, chat: false });
  });

  it('supports sending only to chat or to both gallery and chat', async () => {
    const { onMake } = await open();
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(screen.getByTestId('beloved-video-preview')).toBeInTheDocument());
    fireEvent.click(screen.getByTestId('beloved-video-dest-chat'));
    expect(screen.getByTestId('beloved-video-save')).toHaveTextContent('Send to chat');
    fireEvent.click(screen.getByTestId('beloved-video-save'));
    await waitFor(() => expect(onMake).toHaveBeenCalledTimes(1));
    expect(onMake.mock.calls[0][1]).toEqual({ gallery: false, chat: true });

    fireEvent.click(screen.getByTestId('beloved-video-dest-gallery'));
    expect(screen.getByTestId('beloved-video-save')).toHaveTextContent('Add to gallery & send to chat');
    fireEvent.click(screen.getByTestId('beloved-video-save'));
    await waitFor(() => expect(onMake).toHaveBeenCalledTimes(2));
    expect(onMake.mock.calls[1][1]).toEqual({ gallery: true, chat: true });
  });

  it('lets the user download or discard without saving to gallery or chat', async () => {
    const { onCancel, onMake } = await open();
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(screen.getByTestId('beloved-video-download')).toBeEnabled());
    fireEvent.click(screen.getByTestId('beloved-video-download'));
    expect(onMake).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('beloved-video-close'));
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onMake).not.toHaveBeenCalled();
  });

  it('starts a single couple photo from its exact faces by default', async () => {
    await open([photos[0]]);
    expect(screen.getByTestId('beloved-video-start-from-photo')).toBeChecked();
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
    expect(createVideoJob.mock.calls[0][0]).toMatchObject({
      mode: 'reference',
      start_image: LAKE,
      face_profiles: FACES,
    });
    expect(createVideoJob.mock.calls[0][0].ref_images).toBeUndefined();
  });

  it('can recompose a single couple photo instead of starting from it', async () => {
    await open([photos[0]]);
    fireEvent.click(screen.getByTestId('beloved-video-start-from-photo'));
    expect(screen.getByTestId('beloved-video-start-from-photo')).not.toBeChecked();
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
    expect(createVideoJob.mock.calls[0][0]).toMatchObject({
      mode: 'reference',
      ref_images: [LAKE],
      face_profiles: FACES,
    });
    expect(createVideoJob.mock.calls[0][0].start_image).toBeUndefined();
  });

  it('sends the keyframes in the order shown', async () => {
    await open();
    fireEvent.click(screen.getByTestId('beloved-video-mode-keyframes'));
    fireEvent.click(screen.getByRole('button', { name: 'Move picture 1 later' }));
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Turn to the camera' } });
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
    expect(createVideoJob.mock.calls[0][0]).toMatchObject({
      mode: 'keyframes',
      keyframes: [HILL, LAKE],
    });
  });

  it('removes a reference photo and sends only the rest', async () => {
    await open(threePhotos);
    expect(screen.getByTestId('beloved-video-reference-photos')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove At the lake' }));
    expect(screen.queryByRole('button', { name: 'Remove At the lake' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Remove On the hill' })).toBeEnabled();
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
    expect(createVideoJob.mock.calls[0][0]).toMatchObject({ mode: 'reference', ref_images: [HILL, FIELD] });
    // The last photo cannot be removed (a reference still needs one).
    fireEvent.click(screen.getByRole('button', { name: 'Remove On the hill' }));
    fireEvent.click(screen.getByRole('button', { name: 'Remove In the field' }));
    expect(screen.getByRole('button', { name: 'Remove In the field' })).toBeDisabled();
  });

  it('removes one keyframe photo and keeps the rest in order', async () => {
    await open(threePhotos);
    fireEvent.click(screen.getByTestId('beloved-video-mode-keyframes'));
    fireEvent.click(screen.getByRole('button', { name: 'Remove On the hill' }));
    expect(screen.getByTestId('beloved-video-order')).toHaveTextContent('2');
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Turn towards the camera' } });
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
    expect(createVideoJob.mock.calls[0][0]).toMatchObject({ mode: 'keyframes', keyframes: [LAKE, FIELD] });
  });

  it('holds the last two keyframes in place', async () => {
    await open();
    fireEvent.click(screen.getByTestId('beloved-video-mode-keyframes'));
    expect(screen.getByRole('button', { name: 'Remove At the lake' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Remove On the hill' })).toBeDisabled();
  });

  it('needs two photos to stitch motion', async () => {
    await open([photos[0]]);
    expect(screen.getByTestId('beloved-video-mode-keyframes')).toBeDisabled();
    expect(screen.getByTestId('beloved-video-mode-reference')).toHaveAttribute('aria-pressed', 'true');
  });

  it('asks for a GIF and shows it as a moving picture', async () => {
    const { onMake } = await open();
    fireEvent.click(screen.getByTestId('beloved-video-format-gif'));
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Blow a kiss' } });
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(screen.getByTestId('beloved-video-preview')).toBeInTheDocument());
    expect(createVideoJob.mock.calls[0][0]).toMatchObject({ output_format: 'gif' });
    expect(screen.getByTestId('beloved-video-preview').tagName).toBe('IMG');
    fireEvent.click(screen.getByTestId('beloved-video-dest-gallery'));
    fireEvent.click(screen.getByTestId('beloved-video-save'));
    await waitFor(() => expect(onMake).toHaveBeenCalled());
    expect(onMake.mock.calls[0][0]).toMatchObject({ kind: 'gif', mime: 'image/gif' });
    expect(onMake.mock.calls[0][1]).toEqual({ gallery: true, chat: false });
  });

  it('sends audio only for a video, with its prompt', async () => {
    await open();
    expect(screen.getByTestId('beloved-video-audio')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('beloved-video-audio'));
    fireEvent.change(screen.getByTestId('beloved-video-audio-prompt'), { target: { value: 'Say hello' } });
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Waves hello' } });
    fireEvent.click(screen.getByTestId('beloved-video-format-gif'));
    expect(screen.queryByTestId('beloved-video-audio')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('beloved-video-format-video'));
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
    expect(createVideoJob.mock.calls[0][0]).toMatchObject({ with_audio: true, audio_prompt: 'Say hello' });
  });

  it('says what went wrong and lets the person try again', async () => {
    await open();
    createVideoJob.mockResolvedValueOnce({ status: 'FAILURE', message: 'The video server is busy' });
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Dance' } });
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    expect(await screen.findByRole('alert')).toHaveTextContent('The video server is busy');
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(screen.getByTestId('beloved-video-preview')).toBeInTheDocument());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('stops the generation without closing the studio', async () => {
    const { onCancel, onMake } = await open();
    createVideoJob.mockImplementation((_payload, { signal }: { signal: AbortSignal }) => new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('Cancelled.', 'AbortError')));
    }));
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Dance' } });
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    fireEvent.click(await screen.findByTestId('beloved-video-stop'));
    await waitFor(() => expect(screen.getByTestId('beloved-video-make')).toBeEnabled());
    expect(onMake).not.toHaveBeenCalled();
    expect(onCancel).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('closing cancels the job and leaves', async () => {
    const { onCancel } = await open();
    createVideoJob.mockImplementation((_payload, { signal }: { signal: AbortSignal }) => new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('Cancelled.', 'AbortError')));
    }));
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Dance' } });
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    fireEvent.click(screen.getByTestId('beloved-video-close'));
    await waitFor(() => expect(onCancel).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps photos, prompt, and an in-flight generation across lock/unlock unmount and remount', async () => {
    let resolveJob!: (value: unknown) => void;
    let seenSignal: AbortSignal | undefined;
    createVideoJob.mockImplementation((_payload, { signal }: { signal: AbortSignal }) => {
      seenSignal = signal;
      return new Promise((resolve) => {
        resolveJob = resolve;
      });
    });

    const token = 'chat-keep-spot';
    openVideoSession(token, [
      { id: 0, blob: 'b0', mime: 'image/jpeg', name: 'At the lake' },
      { id: 1, blob: 'b1', mime: 'image/jpeg', name: 'On the hill' },
    ]);
    const keyedPhotos: BelovedVideoPhoto[] = [
      { id: 0, url: LAKE, name: 'At the lake' },
      { id: 1, url: HILL, name: 'On the hill' },
    ];
    const onCancel = vi.fn();
    const onMake = vi.fn();

    const first = render(<BelovedVideoStudio token={token} photos={keyedPhotos} faceProfiles={FACES} onCancel={onCancel} onMake={onMake} />);
    fireEvent.click(screen.getByTestId('beloved-video-mode-keyframes'));
    fireEvent.click(screen.getByRole('button', { name: 'Move picture 1 later' }));
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Smooth dusk transition' } });
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(screen.getByTestId('beloved-video-stop')).toBeInTheDocument());

    // Switching tabs locks the vault and unmounts the studio: generation must NOT be aborted.
    first.unmount();
    expect(seenSignal?.aborted).toBe(false);

    // The server finishes rendering while the tab is hidden / locked.
    resolveJob(videoDone);

    // Coming back and unlocking remounts the studio with the exact same prompt, mode, order, and finished preview.
    render(<BelovedVideoStudio token={token} photos={keyedPhotos} faceProfiles={FACES} onCancel={onCancel} onMake={onMake} />);
    await waitFor(() => expect(screen.getByTestId('beloved-video-preview')).toBeInTheDocument());
    expect(screen.getByTestId('beloved-video-prompt')).toHaveValue('Smooth dusk transition');
    expect(screen.getByTestId('beloved-video-mode-keyframes')).toHaveAttribute('aria-pressed', 'true');
  });

  it('generates an editable prompt, matches duration, and offers clickable direction chips', async () => {
    suggestVideoPrompt.mockResolvedValueOnce({
      status: 'SUCCESS',
      prompt: 'Smooth golden-hour transition from the lake to the sunlit hill.',
      suggested_duration: 3,
      duration_reason: 'Matched 3s across 1 transition (~3.0s each)',
      directions: [
        { label: 'Natural & subtle', prompt: 'Smooth golden-hour transition from the lake to the sunlit hill.' },
        { label: 'Cinematic drift', prompt: 'Slow cinematic camera glide from the lake shore up to the hill.' },
      ],
      audio_prompt: '',
    });

    render(<BelovedVideoStudio photos={photos} faceProfiles={FACES} onCancel={vi.fn()} onMake={vi.fn()} />);
    fireEvent.click(screen.getByTestId('beloved-video-mode-keyframes'));
    fireEvent.click(screen.getByTestId('beloved-video-suggest'));

    await waitFor(() =>
      expect(screen.getByTestId('beloved-video-prompt')).toHaveValue(
        'Smooth golden-hour transition from the lake to the sunlit hill.',
      ),
    );
    expect(suggestVideoPrompt.mock.calls[0][0]).toMatchObject({
      mode: 'keyframes',
      images: [LAKE, HILL],
      output_format: 'video',
      with_audio: false,
      finish: 'smooth',
    });
    expect(screen.getByTestId('beloved-video-length')).toHaveValue('3');
    expect(screen.getByTestId('beloved-video-duration-reason')).toHaveTextContent('Matched 3s');

    // Clicking a direction chip swaps the prompt and remains fully editable.
    fireEvent.click(screen.getByTestId('beloved-video-direction-1'));
    expect(screen.getByTestId('beloved-video-prompt')).toHaveValue(
      'Slow cinematic camera glide from the lake shore up to the hill.',
    );
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), {
      target: { value: 'Slow cinematic camera glide with a warm smile.' },
    });
    expect(screen.getByTestId('beloved-video-prompt')).toHaveValue(
      'Slow cinematic camera glide with a warm smile.',
    );
  });

  describe('face profiles and live add-ons', () => {
    async function openWithFaces(faces = FACES) {
      const onCancel = vi.fn();
      const onMake = vi.fn();
      render(<BelovedVideoStudio photos={photos} faceProfiles={faces} onCancel={onCancel} onMake={onMake} />);
      fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Move naturally' } });
      await waitFor(() => expect(screen.getByTestId('beloved-video-make')).toBeEnabled());
      return { onCancel, onMake };
    }

    it('blocks a clip and explains why when both saved face profiles are missing', async () => {
      render(<BelovedVideoStudio photos={photos} onCancel={vi.fn()} onMake={vi.fn()} />);
      fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Move naturally' } });
      expect(screen.getByTestId('beloved-video-faces-required')).toHaveTextContent('Save both face profiles');
      expect(screen.getByTestId('beloved-video-make')).toBeDisabled();
      expect(screen.getByTestId('beloved-video-suggest')).toBeDisabled();
      expect(screen.queryByTestId('beloved-video-faces')).not.toBeInTheDocument();
    });

    it('blocks a clip when only one face profile group is available', async () => {
      render(<BelovedVideoStudio photos={photos} faceProfiles={[[LAKE]]} onCancel={vi.fn()} onMake={vi.fn()} />);
      fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Move naturally' } });
      expect(screen.getByTestId('beloved-video-faces-required')).toBeInTheDocument();
      expect(screen.getByTestId('beloved-video-make')).toBeDisabled();
    });

    it('waits for saved face profiles before allowing a clip to start', async () => {
      const onCancel = vi.fn();
      const onMake = vi.fn();
      const view = render(
        <BelovedVideoStudio photos={photos} faceProfilesLoading onCancel={onCancel} onMake={onMake} />,
      );
      fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Move naturally' } });
      expect(screen.getByTestId('beloved-video-faces-loading')).toBeInTheDocument();
      expect(screen.getByTestId('beloved-video-make')).toBeDisabled();
      expect(screen.getByTestId('beloved-video-suggest')).toBeDisabled();
      view.rerender(
        <BelovedVideoStudio photos={photos} faceProfiles={FACES} onCancel={onCancel} onMake={onMake} />,
      );
      await waitFor(() => expect(screen.getByTestId('beloved-video-make')).toBeEnabled());
      expect(screen.queryByTestId('beloved-video-faces-loading')).not.toBeInTheDocument();
      expect(screen.getByTestId('beloved-video-faces-ready').textContent).toContain('Both saved face profiles are ready');
      expect(screen.queryByTestId('beloved-video-faces')).not.toBeInTheDocument();
    });

    it('always sends both saved face profiles with the job', async () => {
      await openWithFaces();
      expect(screen.getByTestId('beloved-video-faces-ready')).toBeInTheDocument();
      fireEvent.click(screen.getByTestId('beloved-video-make'));
      await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
      expect(createVideoJob.mock.calls[0][0]).toMatchObject({ face_profiles: FACES });
    });

    it('offers both saved face profiles to prompt suggestions too', async () => {
      suggestVideoPrompt.mockResolvedValue({ status: 'SUCCESS', prompt: 'A warm wave on the porch.' });
      await openWithFaces();
      fireEvent.click(screen.getByTestId('beloved-video-suggest'));
      await waitFor(() => expect(suggestVideoPrompt).toHaveBeenCalled());
      expect(suggestVideoPrompt.mock.calls[0][0]).toMatchObject({ face_profiles: FACES });
    });

    it('shows live add-ons and warnings from prompt suggestions and sends selected add-ons with the job', async () => {
      suggestVideoPrompt.mockResolvedValueOnce({
        status: 'SUCCESS',
        prompt: 'A gentle golden-hour kiss by the lake.',
        suggested_duration: 4,
        duration_reason: 'Matched a natural beat.',
        directions: [{ label: 'Natural', prompt: 'A gentle golden-hour kiss by the lake.' }],
        audio_prompt: '',
        lora: ['kiss_addon', 'motion_addon'],
        lora_details: [
          { name: 'kiss_addon', label: 'Warm Kiss', about: 'A gentle kiss.', strength: 0.7, words: 'soft cue' },
          { name: 'motion_addon', label: 'Smooth Motion', about: 'Natural motion.', strength: 0.6, words: '' },
        ],
        warnings: ['Requested add-on "gone_addon" is not available and was skipped.'],
      });
      await openWithFaces();
      fireEvent.click(screen.getByTestId('beloved-video-suggest'));
      await waitFor(() => expect(screen.getByTestId('beloved-video-addons')).toBeInTheDocument());
      expect(screen.getByTestId('beloved-video-addon-kiss_addon')).toHaveTextContent('Warm Kiss');
      expect(screen.getByTestId('beloved-video-addon-motion_addon')).toHaveTextContent('Smooth Motion');
      expect(screen.getByTestId('beloved-video-addon-warnings')).toHaveTextContent('gone_addon');
      fireEvent.click(screen.getByTestId('beloved-video-make'));
      await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
      expect(createVideoJob.mock.calls[0][0]).toMatchObject({
        face_profiles: FACES,
        lora: ['kiss_addon', 'motion_addon'],
      });
    });

    it('offers every installed add-on, keeps face swap always on, and caps picks at two', async () => {
      await openWithFaces();
      await waitFor(() => expect(screen.getByTestId('beloved-video-addon-picker')).toBeInTheDocument());
      const faceSwap = screen.getByTestId('beloved-video-addon-studio_face_swap_ltx');
      expect(faceSwap).toBeDisabled();
      expect(faceSwap).toHaveTextContent('always on');
      fireEvent.click(screen.getByTestId('beloved-video-addon-kiss_addon'));
      expect(screen.getByTestId('beloved-video-addon-kiss_addon')).toHaveAttribute('aria-pressed', 'true');
      fireEvent.click(screen.getByTestId('beloved-video-addon-motion_addon'));
      expect(screen.getByTestId('beloved-video-addon-motion_addon')).toHaveAttribute('aria-pressed', 'true');
      // Two own picks are the cap: the third refuses until a slot frees up.
      expect(screen.getByTestId('beloved-video-addon-warm_addon')).toBeDisabled();
      fireEvent.click(screen.getByTestId('beloved-video-addon-kiss_addon'));
      expect(screen.getByTestId('beloved-video-addon-warm_addon')).toBeEnabled();
      fireEvent.click(screen.getByTestId('beloved-video-addon-warm_addon'));
      fireEvent.click(screen.getByTestId('beloved-video-make'));
      await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
      expect(createVideoJob.mock.calls[0][0].lora).toEqual(['motion_addon', 'warm_addon']);
    });

    it('seeds the picker from suggestions and never picks face swap itself', async () => {
      suggestVideoPrompt.mockResolvedValueOnce({
        status: 'SUCCESS',
        prompt: 'A gentle kiss.',
        lora_details: [
          { name: 'studio_face_swap_ltx', label: 'Face swap' },
          { name: 'kiss_addon', label: 'Warm Kiss' },
        ],
        warnings: [],
      });
      await openWithFaces();
      fireEvent.click(screen.getByTestId('beloved-video-suggest'));
      await waitFor(() => expect(screen.getByTestId('beloved-video-addon-kiss_addon')).toHaveAttribute('aria-pressed', 'true'));
      fireEvent.click(screen.getByTestId('beloved-video-make'));
      await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
      expect(createVideoJob.mock.calls[0][0].lora).toEqual(['kiss_addon']);
    });

    it('shows selected add-ons and warnings returned by the finished job', async () => {
      createVideoJob.mockResolvedValueOnce({
        ...videoDone,
        lora: ['kiss_addon'],
        lora_details: [{ name: 'kiss_addon', label: 'Warm Kiss', about: 'A gentle kiss.', strength: 0.7 }],
        warnings: ['A requested add-on was unavailable.'],
      });
      await openWithFaces();
      fireEvent.click(screen.getByTestId('beloved-video-make'));
      await waitFor(() => expect(screen.getByTestId('beloved-video-preview')).toBeInTheDocument());
      expect(screen.getByTestId('beloved-video-addon-kiss_addon')).toHaveTextContent('Warm Kiss');
      expect(screen.getByTestId('beloved-video-addon-warnings')).toHaveTextContent('unavailable');
    });

    it('lets the couple choose a softer finish for their private scene', async () => {
      await open();
      fireEvent.click(screen.getByTestId('beloved-video-finish-tender'));
      expect(screen.getByTestId('beloved-video-finish-tender')).toHaveAttribute('aria-pressed', 'true');
      fireEvent.click(screen.getByTestId('beloved-video-make'));
      await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
      expect(createVideoJob.mock.calls[0][0].finish).toBe('tender');
      expect(createVideoJob.mock.calls[0][0].lora).toBeUndefined();
    });

    it('offers discreet scene ideas that set the prompt and finish', async () => {
      await open();
      const idea = screen.getByTestId('beloved-video-idea-soft-kiss');
      fireEvent.click(idea);
      expect(idea).toHaveAttribute('aria-pressed', 'true');
      const ideaPrompt = (screen.getByTestId('beloved-video-prompt') as HTMLTextAreaElement).value;
      expect(ideaPrompt).toContain('tender romantic moment');
      expect(ideaPrompt).toContain('one woman and one man, husband and wife');
      expect(ideaPrompt).toContain('no one else');
      expect(screen.getByTestId('beloved-video-finish-tender')).toHaveAttribute('aria-pressed', 'true');
      fireEvent.click(screen.getByTestId('beloved-video-make'));
      await waitFor(() => expect(createVideoJob).toHaveBeenCalled());
      expect(createVideoJob.mock.calls[0][0].finish).toBe('tender');
      expect(createVideoJob.mock.calls[0][0].lora).toBeUndefined();
    });
  });

  it('lets the couple choose a romance level for prompt ideas and remembers it', async () => {
    window.localStorage.removeItem('beloved-video-romance-level');
    suggestVideoPrompt.mockResolvedValueOnce({ status: 'SUCCESS', prompt: 'A warm evening together.' });
    await open();
    expect(screen.getByTestId('beloved-video-romance-1')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByTestId('beloved-video-romance-3'));
    expect(screen.getByTestId('beloved-video-romance-3')).toHaveAttribute('aria-pressed', 'true');
    expect(window.localStorage.getItem('beloved-video-romance-level')).toBe('3');
    expect(screen.getByTestId('beloved-video-romance-hint')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('beloved-video-suggest'));
    await waitFor(() => expect(suggestVideoPrompt).toHaveBeenCalled());
    expect(suggestVideoPrompt.mock.calls[0][0]).toMatchObject({ romance_level: 3 });
    fireEvent.click(screen.getByTestId('beloved-video-romance-6'));
    fireEvent.click(screen.getByTestId('beloved-video-idea-soft-kiss'));
    expect(screen.getByTestId('beloved-video-romance-3')).toHaveAttribute('aria-pressed', 'true');
    expect(window.localStorage.getItem('beloved-video-romance-level')).toBe('3');
  });
});

describe('cast picker', () => {

  it('follows the photo by default and says who it found', async () => {
    analyzeVideoPhotos.mockReset().mockResolvedValue({ status: 'SUCCESS', names: ['spouse1'], cast: 'solo' });
    await open();
    await waitFor(() => expect(analyzeVideoPhotos).toHaveBeenCalled());
    expect(screen.getByTestId('beloved-video-cast-hint').textContent).toMatch(/one of us alone/);
    expect(screen.getByTestId('beloved-video-cast-auto')).toBeEnabled();
    expect(screen.getByTestId('beloved-video-cast-couple')).toBeEnabled();
  });

  it('reports both spouses for a couple photo', async () => {
    analyzeVideoPhotos.mockReset().mockResolvedValue({
      status: 'SUCCESS',
      store: 'beloved',
      photos: [{ index: 0, description: 'A couple together by a lake.', names: ['spouse1', 'spouse2'], key: 'blob-1', stored: false }],
      names: ['spouse1', 'spouse2'],
      cast: 'couple',
      face_notes: ['Face reference (spouse 1, photo 1): A couple together.'],
    });
    await open();
    await waitFor(() => expect(screen.getByTestId('beloved-video-cast-couple')).toHaveAttribute('aria-pressed', 'true'));
  });

  it('passes an explicit cast choice to the suggest call', async () => {
    analyzeVideoPhotos.mockReset().mockResolvedValue({
      status: 'SUCCESS',
      store: 'beloved',
      photos: [{ index: 0, description: 'A couple together by a lake.', names: ['spouse1', 'spouse2'], key: 'blob-1', stored: false }],
      names: ['spouse1', 'spouse2'],
      cast: 'couple',
      face_notes: ['Face reference (spouse 1, photo 1): A couple together.'],
    });
    await open();
    await waitFor(() => expect(analyzeVideoPhotos).toHaveBeenCalled());
    fireEvent.click(screen.getByTestId('beloved-video-cast-solo2'));
    await waitFor(() => expect(screen.getByTestId('beloved-video-cast-hint').textContent).toMatch(/exactly who you picked/));
    suggestVideoPrompt.mockResolvedValue({ status: 'SUCCESS', prompt: 'A quiet evening scene.', suggested_duration: 5, directions: [], lora_details: [], warnings: [], scene_cast: 'solo2' });
    fireEvent.click(screen.getByTestId('beloved-video-suggest'));
    await waitFor(() => expect(suggestVideoPrompt).toHaveBeenCalled());
    expect(suggestVideoPrompt.mock.calls.at(-1)?.[0]).toMatchObject({ scene_cast: 'solo2' });
  });
});

it('names the cast options after the couple when the names are known', async () => {
  clearAllVideoSessions();
  analyzeVideoPhotos.mockReset().mockResolvedValue({ status: 'SUCCESS', names: ['spouse1'], cast: 'solo' });
  const onCancel = vi.fn();
  const onMake = vi.fn(async () => undefined);
  render(
    <BelovedVideoStudio photos={photos} faceProfiles={FACES} spouseNames={['Michele', 'Jeremiah']} onCancel={onCancel} onMake={onMake} />,
  );
  await waitFor(() => expect(screen.getByTestId('beloved-video-prompt')).toBeEnabled());
  fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'Move naturally' } });
  await waitFor(() => expect(screen.getByTestId('beloved-video-make')).toBeEnabled());
  await waitFor(() => expect(screen.getByTestId('beloved-video-cast-hint').textContent).toMatch(/just Michele/));
  expect(screen.getByTestId('beloved-video-cast-solo1').textContent).toContain('Just Michele');
  expect(screen.getByTestId('beloved-video-cast-solo2').textContent).toContain('Just Jeremiah');
});
