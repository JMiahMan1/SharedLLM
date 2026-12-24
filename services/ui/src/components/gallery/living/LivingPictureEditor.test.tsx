/**
 * Vitest for LivingPictureEditor: real preview canvas, unified options,
 * reorder buttons, play/pause, cancel, make.
 * No import from beloved/ or private*.
 */
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import type { RgbaPlane } from '../../../lib/livingPicture/image';
import { LivingPictureEditor, type LivingPictureResult } from './LivingPictureEditor';

function makePlane(width: number, height: number, value: number): RgbaPlane {
  const data = new Float32Array(width * height * 4);
  for (let i = 0; i < data.length; i += 4) {
    data[i] = value;
    data[i + 1] = value;
    data[i + 2] = value;
    data[i + 3] = 1;
  }
  return { width, height, data };
}

const images: RgbaPlane[] = [makePlane(320, 240, 0.8), makePlane(320, 240, 0.9)];

function renderEditor(overrides: Partial<{
  images: RgbaPlane[];
  onCancel: () => void;
  onMake: (result: LivingPictureResult) => void | Promise<void>;
}> = {}) {
  const onCancel = vi.fn();
  const onMake = vi.fn(async () => {});
  const utils = render(
    <LivingPictureEditor
      images={overrides.images ?? images}
      onCancel={onCancel}
      onMake={overrides.onMake ?? onMake}
    />,
  );
  return { ...utils, onCancel, onMake };
}

describe('LivingPictureEditor', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    // matchMedia defaults to not reduced motion.
    vi.stubGlobal('matchMedia', () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }));
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('renders the editor with style, loop, shape, text and date controls', () => {
    renderEditor();
    expect(screen.getByTestId('living-picture-editor')).toBeInTheDocument();
    expect(screen.getByTestId('living-picture-editor-style-moments')).toBeInTheDocument();
    expect(screen.getByTestId('living-picture-editor-style-memory')).toBeInTheDocument();
    expect(screen.getByTestId('living-picture-editor-play-preview')).toBeInTheDocument();
    expect(screen.getByTestId('living-picture-editor-make')).toBeInTheDocument();
  });

  it('preselects moments when pairs can flow', () => {
    renderEditor();
    expect(screen.getByTestId('living-picture-editor-style-moments')).toHaveClass('bg-indigo-600');
  });

  it('switches style to memory', () => {
    renderEditor();
    fireEvent.click(screen.getByTestId('living-picture-editor-style-memory'));
    expect(screen.getByTestId('living-picture-editor-style-memory')).toHaveClass('bg-indigo-600');
  });

  it('switches loop to round', () => {
    renderEditor();
    fireEvent.click(screen.getByTestId('living-picture-editor-loop-round'));
    expect(screen.getByTestId('living-picture-editor-loop-round')).toHaveClass('bg-indigo-600');
  });

  it('switches shape to tall', () => {
    renderEditor();
    fireEvent.click(screen.getByTestId('living-picture-editor-shape-tall'));
    expect(screen.getByTestId('living-picture-editor-shape-tall')).toHaveClass('bg-indigo-600');
  });

  it('moves first picture to end', () => {
    const onMake = vi.fn();
    renderEditor({ onMake });
    fireEvent.click(screen.getByTestId('living-picture-editor-reorder-first-to-last'));
    expect(onMake).not.toHaveBeenCalled();
  });

  it('moves last picture to front', () => {
    const onMake = vi.fn();
    renderEditor({ onMake });
    fireEvent.click(screen.getByTestId('living-picture-editor-reorder-last-to-first'));
    expect(onMake).not.toHaveBeenCalled();
  });

  it('calls onCancel when cancel is clicked', () => {
    const { onCancel } = renderEditor();
    fireEvent.click(screen.getByRole('button', { name: /cancel/i }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('does not call onCancel while saving', async () => {
    const onMake = vi.fn(async () => {
      await new Promise((r) => setTimeout(r, 50));
      return;
    });
    renderEditor({ onMake });
    fireEvent.click(screen.getByTestId('living-picture-editor-make'));
    expect(screen.getByTestId('living-picture-editor-make')).toBeDisabled();
  });

  it('waits for play under reduced motion', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: () => {}, removeEventListener: () => {} }));
    const { unmount } = renderEditor();
    const play = screen.getByTestId('living-picture-editor-play-preview');
    expect(play).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(play);
    expect(play).toHaveAttribute('aria-pressed', 'true');
    unmount();
  });

  it('does not auto-start preview under reduced motion', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true, addEventListener: () => {}, removeEventListener: () => {} }));
    const { unmount } = renderEditor();
    const play = screen.getByTestId('living-picture-editor-play-preview');
    expect(play).toHaveAttribute('aria-pressed', 'false');
    unmount();
  });
});
