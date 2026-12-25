import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { CollageEditor } from './CollageEditor';

const PICTURES = [
  { url: 'blob:one', name: 'One' },
  { url: 'blob:two', name: 'Two' },
  { url: 'blob:three', name: 'Three' },
];

class FakeImage {
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  naturalWidth = 120;
  naturalHeight = 90;
  private _src = '';
  get src() {
    return this._src;
  }
  set src(value: string) {
    this._src = value;
    // Resolve on the next tick so React effects can attach onload first.
    setTimeout(() => this.onload?.(), 0);
  }
}

function mockCanvas() {
  const ctx = {
    save: vi.fn(),
    restore: vi.fn(),
    fillRect: vi.fn(),
    beginPath: vi.fn(),
    moveTo: vi.fn(),
    arcTo: vi.fn(),
    closePath: vi.fn(),
    clip: vi.fn(),
    drawImage: vi.fn(),
    fillStyle: '',
  };
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((cb: BlobCallback) => {
    cb(new Blob(['jpeg-bytes'], { type: 'image/jpeg' }));
  });
  return ctx;
}

describe('CollageEditor', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.stubGlobal('Image', FakeImage as unknown as typeof Image);
    mockCanvas();
  });

  it('chooses a layout, swaps pictures, edits the look, and saves a JPEG collage', async () => {
    const onCancel = vi.fn();
    const onSave = vi.fn<(result: { blob: Blob; mime: string; width: number; height: number }) => Promise<void>>(async () => undefined);
    render(<CollageEditor pictures={PICTURES} onCancel={onCancel} onSave={onSave} />);

    // The editor opens and shows the live preview once pictures load.
    expect(screen.getByRole('dialog', { name: 'Make a collage' })).toBeInTheDocument();
    await waitFor(() => expect(screen.getByTestId('collage-preview')).toBeInTheDocument());
    await waitFor(() => expect(screen.getByTestId('collage-save')).toBeEnabled());

    // Choose a different layout.
    const layoutButtons = screen.getAllByTestId(/^collage-layout-/);
    expect(layoutButtons.length).toBeGreaterThan(1);
    fireEvent.click(layoutButtons[1]);
    expect(layoutButtons[1]).toHaveAttribute('aria-pressed', 'true');

    // Swap two pictures using the arrow controls.
    fireEvent.click(screen.getByTestId('collage-move-right-0'));
    // The first position now shows what used to be picture 2.
    expect(screen.getByTestId('collage-picture-0')).toHaveAttribute('aria-label', expect.stringContaining('Two'));

    // Move and zoom the selected picture, then change border and colour.
    fireEvent.change(screen.getByTestId('collage-zoom'), { target: { value: '2' } });
    expect(screen.getByTestId('collage-zoom')).toHaveValue('2');
    fireEvent.change(screen.getByTestId('collage-border'), { target: { value: '18' } });
    expect(screen.getByTestId('collage-border')).toHaveValue('18');
    const colourButtons = screen.getAllByTestId(/^collage-colour-/);
    fireEvent.click(colourButtons[1]);
    expect(colourButtons[1]).toHaveAttribute('aria-pressed', 'true');

    // Save: the finished collage is a JPEG at the expected size for the chosen portrait layout.
    fireEvent.click(screen.getByTestId('collage-save'));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const result = onSave.mock.calls[0][0];
    expect(result).toBeDefined();
    expect(result.mime).toBe('image/jpeg');
    expect(result.blob).toBeInstanceOf(Blob);
    expect(result.blob.type).toBe('image/jpeg');
    expect(result.width).toBe(1152);
    expect(result.height).toBe(1600);
    expect(onCancel).not.toHaveBeenCalled();
  });

  it('keeps zoom and position with the picture when it changes places', async () => {
    render(<CollageEditor pictures={PICTURES} onCancel={vi.fn()} onSave={vi.fn()} />);
    await waitFor(() => expect(screen.getByTestId('collage-save')).toBeEnabled());
    fireEvent.change(screen.getByTestId('collage-zoom'), { target: { value: '2' } });

    fireEvent.click(screen.getByTestId('collage-move-right-0'));

    expect(screen.getByTestId('collage-picture-1')).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('collage-zoom')).toHaveValue('2');
    fireEvent.click(screen.getByTestId('collage-picture-0'));
    expect(screen.getByTestId('collage-zoom')).toHaveValue('1');
  });

  it('moves the picture exactly as far as the finger', async () => {
    const ctx = mockCanvas();
    render(<CollageEditor pictures={PICTURES} onCancel={vi.fn()} onSave={vi.fn()} />);
    await waitFor(() => expect(screen.getByTestId('collage-save')).toBeEnabled());
    fireEvent.change(screen.getByTestId('collage-zoom'), { target: { value: '2' } });
    const canvas = screen.getByTestId('collage-preview') as HTMLCanvasElement;
    canvas.setPointerCapture = vi.fn();
    // Shown at half its drawn size: 10 px of the finger are 20 px of the drawing.
    vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, canvas.width / 2, canvas.height / 2));
    const firstDraw = () => ctx.drawImage.mock.calls.at(-PICTURES.length) as number[];
    const before = firstDraw();

    fireEvent(canvas, new MouseEvent('pointerdown', { bubbles: true, clientX: 30, clientY: 30 }));
    fireEvent(canvas, new MouseEvent('pointermove', { bubbles: true, clientX: 40, clientY: 30 }));

    const after = firstDraw();
    const drawnPerSource = after[7] / after[3];
    expect((before[1] - after[1]) * drawnPerSource).toBeCloseTo(20, 1);
  });
});
