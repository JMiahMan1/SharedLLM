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
    translate: vi.fn(),
    rotate: vi.fn(),
    scale: vi.fn(),
    fillText: vi.fn(),
    fillStyle: '',
    font: '',
    textAlign: '',
    textBaseline: '',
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

  it('adds text, edits it, turns it and saves the collage with the text in it', async () => {
    const ctx = mockCanvas();
    const onSave = vi.fn<(result: { blob: Blob; mime: string; width: number; height: number }) => Promise<void>>(async () => undefined);
    render(<CollageEditor pictures={PICTURES} onCancel={vi.fn()} onSave={onSave} />);
    await waitFor(() => expect(screen.getByTestId('collage-save')).toBeEnabled());

    // Add text and the editing panel for it opens.
    fireEvent.change(screen.getByTestId('collage-text-input'), { target: { value: 'Hello' } });
    fireEvent.click(screen.getByTestId('collage-add-text'));
    expect(screen.getByTestId('collage-overlay-chip-0')).toHaveTextContent('Hello');
    expect(screen.getByTestId('collage-overlay-editor')).toBeInTheDocument();

    // Edit the text, pick a colour, change size and turn.
    fireEvent.change(screen.getByTestId('collage-overlay-text'), { target: { value: 'Hello again' } });
    fireEvent.click(screen.getByTestId('collage-overlay-colour-0'));
    expect(screen.getByTestId('collage-overlay-colour-0')).toHaveAttribute('aria-pressed', 'true');
    fireEvent.change(screen.getByTestId('collage-overlay-size'), { target: { value: '2' } });
    expect(screen.getByTestId('collage-overlay-size')).toHaveValue('2');
    fireEvent.change(screen.getByTestId('collage-overlay-rotate'), { target: { value: '15' } });
    expect(screen.getByTestId('collage-overlay-rotate')).toHaveValue('15');

    // Restack and save: the finished picture is drawn with the edited text.
    fireEvent.click(screen.getByTestId('collage-overlay-forward'));
    fireEvent.click(screen.getByTestId('collage-overlay-back'));
    fireEvent.click(screen.getByTestId('collage-save'));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    const texts = (ctx.fillText as unknown as { mock: { calls: unknown[][] } }).mock.calls.map((call) => call[0]);
    expect(texts).toContain('Hello again');
  });

  it('adds a sticker and removes it again', async () => {
    const ctx = mockCanvas();
    render(<CollageEditor pictures={PICTURES} onCancel={vi.fn()} onSave={vi.fn()} />);
    await waitFor(() => expect(screen.getByTestId('collage-save')).toBeEnabled());

    fireEvent.click(screen.getByTestId('collage-sticker-0'));
    expect(screen.getByTestId('collage-overlay-chip-0')).toBeInTheDocument();
    const texts = () => (ctx.fillText as unknown as { mock: { calls: unknown[][] } }).mock.calls.map((call) => call[0]);
    expect(texts()).toContain('⭐');

    // The sticker can be changed and then removed.
    fireEvent.change(screen.getByTestId('collage-overlay-size'), { target: { value: '1.5' } });
    fireEvent.click(screen.getByTestId('collage-overlay-delete'));
    expect(screen.queryByTestId('collage-overlay-chip-0')).not.toBeInTheDocument();
    expect(screen.queryByTestId('collage-overlay-editor')).not.toBeInTheDocument();
  });

  it('drags an overlay on the preview exactly as far as the finger', async () => {
    const ctx = mockCanvas();
    render(<CollageEditor pictures={PICTURES} onCancel={vi.fn()} onSave={vi.fn()} />);
    await waitFor(() => expect(screen.getByTestId('collage-save')).toBeEnabled());
    fireEvent.click(screen.getByTestId('collage-sticker-0'));

    const canvas = screen.getByTestId('collage-preview') as HTMLCanvasElement;
    canvas.setPointerCapture = vi.fn();
    // Shown at half its drawn size: 10 px of the finger are 20 px of the drawing.
    vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, canvas.width / 2, canvas.height / 2));
    const lastTranslate = () => (ctx.translate as unknown as { mock: { calls: number[][] } }).mock.calls.at(-1)!;
    const before = lastTranslate();
    expect(before[0]).toBeCloseTo(canvas.width / 2, 0);

    fireEvent(canvas, new MouseEvent('pointerdown', { bubbles: true, clientX: canvas.width / 4, clientY: canvas.height / 4 }));
    fireEvent(canvas, new MouseEvent('pointermove', { bubbles: true, clientX: canvas.width / 4 + 10, clientY: canvas.height / 4 }));

    // The sticker moved 20 drawing pixels to the right, and stayed on the canvas.
    const after = lastTranslate();
    expect(after[0]).toBeCloseTo(before[0] + 20, 1);
    expect(after[0]).toBeLessThanOrEqual(canvas.width);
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
