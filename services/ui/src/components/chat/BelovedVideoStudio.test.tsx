import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { BelovedVideoStudio, type BelovedVideoPhoto } from './BelovedVideoStudio';

const createVideoJob = vi.hoisted(() => vi.fn());
const readClip = vi.hoisted(() => vi.fn());

vi.mock('../../services/api', async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  return {
    ...actual,
    api: {
      ...(actual.api as Record<string, unknown>),
      createVideoJob: vi.fn().mockImplementation(async (payload: { output_format?: string; ref_images?: string[]; keyframes?: string[] }) => {
        return {
          status: 'SUCCESS',
          data: [{ b64_json: payload.ref_images?.[0] || payload.keyframes?.[0] || '' }],
          mime: payload.output_format === 'gif' ? 'image/gif' : 'video/mp4',
          model: payload.model,
        };
      }),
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

async function open(list: BelovedVideoPhoto[] = photos) {
  const onCancel = vi.fn();
  const onMake = vi.fn(async (result: { kind: string; blob: Blob; mime: string }) => result);
  render(<BelovedVideoStudio photos={list} onCancel={onCancel} onMake={onMake} />);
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
    // The gateway answers with the mime of the format that was asked for.
    createVideoJob.mockReset().mockImplementation(async (payload: { output_format?: string }) => ({
      ...videoDone,
      mime: payload.output_format === 'gif' ? 'image/gif' : 'video/mp4',
    }));
    readClip.mockReset().mockResolvedValue({ duration: 6, width: 64, height: 48, poster: new Uint8Array() });
    URL.createObjectURL = vi.fn(() => 'blob:clip');
    URL.revokeObjectURL = vi.fn();
  });

  it('asks for a reference clip from the photos with the prompt and the length', async () => {
    const { onMake } = await open();
    fireEvent.change(screen.getByTestId('beloved-video-prompt'), { target: { value: 'She waves and laughs' } });
    fireEvent.change(screen.getByTestId('beloved-video-length'), { target: { value: '8' } });
    fireEvent.click(screen.getByTestId('beloved-video-make'));
    await waitFor(() => expect(screen.getByTestId('beloved-video-save')).toBeEnabled());
    expect(createVideoJob.mock.calls[0][0]).toEqual({
      mode: 'reference',
      prompt: 'She waves and laughs',
      output_format: 'video',
      duration_seconds: 8,
      ref_images: [LAKE, HILL],
    });
    expect(screen.getByTestId('beloved-video-preview').tagName).toBe('VIDEO');
    fireEvent.click(screen.getByTestId('beloved-video-save'));
    await waitFor(() => expect(onMake).toHaveBeenCalledTimes(1));
    expect(onMake.mock.calls[0][0]).toMatchObject({ kind: 'video', mime: 'video/mp4', duration: 6 });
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
    await waitFor(() => expect(screen.getByTestId('beloved-video-save')).toBeEnabled());
    expect(createVideoJob.mock.calls[0][0]).toMatchObject({ output_format: 'gif' });
    expect(screen.getByTestId('beloved-video-preview').tagName).toBe('IMG');
    fireEvent.click(screen.getByTestId('beloved-video-save'));
    await waitFor(() => expect(onMake).toHaveBeenCalled());
    expect(onMake.mock.calls[0][0]).toMatchObject({ kind: 'gif', mime: 'image/gif' });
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
    await waitFor(() => expect(screen.getByTestId('beloved-video-save')).toBeEnabled());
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
});
