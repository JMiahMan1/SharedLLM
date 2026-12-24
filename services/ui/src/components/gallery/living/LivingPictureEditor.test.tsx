import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { RgbaPlane } from '../../../lib/livingPicture/image';
import { makeRgbaTexture } from '../../../lib/livingPicture/testing';
import { LivingPictureEditor } from './LivingPictureEditor';

const runSaving = vi.hoisted(() => vi.fn());
vi.mock('../../../lib/livingPicture/saveLivingPicture', () => ({ runSaving }));

const film = { mode: 'mp4', blob: new Blob(['film']), mime: 'video/mp4', poster: new Blob(['still']), width: 64, height: 48, duration: 6 };
const pictures: RgbaPlane[] = [makeRgbaTexture(64, 48, 1), makeRgbaTexture(64, 48, 5), makeRgbaTexture(64, 48, 9)];

async function open(images = pictures) {
  const onCancel = vi.fn();
  const onMake = vi.fn(async () => undefined);
  render(<LivingPictureEditor images={images} note="It goes to the album." onCancel={onCancel} onMake={onMake} />);
  await waitFor(() => expect(screen.getByTestId('living-picture-editor-make')).toBeEnabled());
  return { onCancel, onMake };
}

describe('LivingPictureEditor', () => {
  beforeEach(() => {
    runSaving.mockReset().mockResolvedValue(film);
  });

  it('chooses the style the pictures can carry and explains the others', async () => {
    await open();
    expect(screen.getByTestId('living-picture-editor-style-memory')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('living-picture-editor-style-moments')).toBeDisabled();
    expect(screen.getByText('These pictures are too different for this one')).toBeInTheDocument();
    expect(screen.getByText('It goes to the album.')).toBeInTheDocument();
  });

  it('chooses Moments for shots that line up', async () => {
    await open([pictures[0], pictures[0]]);
    expect(screen.getByTestId('living-picture-editor-style-moments')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('living-picture-editor-style-depth')).toBeDisabled();
  });

  it('makes the film from the pictures in the chosen order with every choice', async () => {
    const { onMake } = await open();
    fireEvent.click(screen.getByRole('button', { name: 'Move picture 1 later' }));
    await waitFor(() => expect(screen.getByTestId('living-picture-editor-make')).toBeEnabled());
    fireEvent.change(screen.getByTestId('living-picture-editor-length'), { target: { value: '12' } });
    fireEvent.change(screen.getByTestId('living-picture-editor-text'), { target: { value: 'By the lake' } });
    fireEvent.click(within(screen.getByRole('group', { name: 'Shape' })).getByText('Square'));
    await waitFor(() => expect(screen.getByTestId('living-picture-editor-make')).toBeEnabled());
    fireEvent.click(screen.getByTestId('living-picture-editor-make'));
    await waitFor(() => expect(onMake).toHaveBeenCalledWith(film));
    const [images, options] = runSaving.mock.calls[0];
    expect(images).toEqual([pictures[1], pictures[0], pictures[2]]);
    expect(options).toMatchObject({ duration: 12, text: 'By the lake', shape: 'square' });
  });

  it('says what went wrong and lets the person try again', async () => {
    const { onMake } = await open();
    runSaving.mockRejectedValueOnce(new Error('The film could not be recorded.'));
    fireEvent.click(screen.getByTestId('living-picture-editor-make'));
    expect(await screen.findByRole('alert')).toHaveTextContent('The film could not be recorded.');
    fireEvent.click(screen.getByTestId('living-picture-editor-make'));
    await waitFor(() => expect(onMake).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('stops while making without keeping anything, and stays open', async () => {
    const { onCancel, onMake } = await open();
    runSaving.mockImplementation((_images, _options, signal: AbortSignal) => new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(new DOMException('Cancelled.', 'AbortError')));
    }));
    fireEvent.click(screen.getByTestId('living-picture-editor-make'));
    fireEvent.click(await screen.findByTestId('living-picture-editor-stop'));
    expect(await screen.findByTestId('living-picture-editor-make')).toBeEnabled();
    expect(onMake).not.toHaveBeenCalled();
    expect(onCancel).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
