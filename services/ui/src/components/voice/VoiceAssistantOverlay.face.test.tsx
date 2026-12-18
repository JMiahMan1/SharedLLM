import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { hasReducedMotionListener, prefersReducedMotion } from 'motion-dom';

/**
 * Jarvis Face companion mode: the persisted view-mode switcher, the hero head
 * view, tap-the-face primary action, captions, errors and typing toggle.
 */

const { stop, start, finish, stopSpeaking, ask } = vi.hoisted(() => ({
  stop: vi.fn(async () => undefined),
  start: vi.fn(async () => undefined),
  finish: vi.fn(async () => undefined),
  stopSpeaking: vi.fn(async () => undefined),
  ask: vi.fn(async () => undefined),
}));
let listener: ((event: { type: string; text?: string; level?: number }) => void) | null = null;

vi.mock('../../plugins/jarvisAssist', () => ({
  JarvisAssist: {
    addListener: async (_name: string, fn: (event: { type: string; text?: string; level?: number }) => void) => {
      listener = fn;
      return {
        remove: async () => {
          listener = null;
        },
      };
    },
    start,
    stop,
    finish,
    stopSpeaking,
    resetConversation: vi.fn(),
    status: async () => ({ running: false, state: 'idle' }),
    speak: async () => undefined,
    setWakePhrase: async () => undefined,
    assistantRole: async () => ({ canHold: false, held: false }),
    requestAssistantRole: async () => undefined,
  },
  askJarvis: ask,
  type: {},
}));

import VoiceAssistantOverlay from './VoiceAssistantOverlay';

const emit = (event: { type: string; text?: string; level?: number }) => {
  act(() => {
    listener?.(event);
  });
};

// motion-dom caches prefers-reduced-motion module-wide; reset it so each test
// reads the current matchMedia on first useReducedMotion call.
const resetMotionDom = () => {
  hasReducedMotionListener.current = false;
  prefersReducedMotion.current = null;
};

const setMatchMedia = (minWidth640: boolean, reduced: boolean) => {
  window.matchMedia = vi.fn((_query: string) => {
    if (_query === '(min-width: 640px)') {
      return { matches: minWidth640, addEventListener: vi.fn(), removeEventListener: vi.fn() };
    }
    if (_query === '(prefers-reduced-motion)') {
      return { matches: reduced, addEventListener: vi.fn(), removeEventListener: vi.fn() };
    }
    return { matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() };
  }) as unknown as typeof window.matchMedia;
};

const renderOverlay = (isOpen = true, onClose = vi.fn()) => {
  const oc = onClose;
  const result = render(<VoiceAssistantOverlay isOpen={isOpen} onClose={oc} />);
  return { ...result, onClose: oc };
};

beforeEach(() => {
  localStorage.clear();
  resetMotionDom();
  setMatchMedia(false, false);
  listener = null;
});

afterEach(() => {
  localStorage.clear();
  resetMotionDom();
  window.matchMedia = vi.fn(() => ({
    matches: false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })) as unknown as typeof window.matchMedia;
});

describe('persisted view-mode switcher', () => {
  it('defaults to Assistant mode (jarvis.voiceViewMode unset)', () => {
    renderOverlay();
    expect(screen.getByTestId('voice-primary')).toBeInTheDocument();
    expect(localStorage.getItem('jarvis.voiceViewMode')).toBeNull();
  });

  it('switches to Jarvis Face and persists the choice to localStorage', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    expect(localStorage.getItem('jarvis.voiceViewMode')).toBe('face');
    expect(screen.getByRole('img', { name: 'Jarvis, ready' })).toBeInTheDocument();
  });

  it('remembers Jarvis Face across remounts', () => {
    const { rerender } = renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    expect(localStorage.getItem('jarvis.voiceViewMode')).toBe('face');

    rerender(<VoiceAssistantOverlay isOpen={false} onClose={vi.fn()} />);

    // Re-open in a fresh container so the preference is read from localStorage.
    const { container } = render(<VoiceAssistantOverlay isOpen onClose={vi.fn()} />);
    expect(localStorage.getItem('jarvis.voiceViewMode')).toBe('face');
    expect(container.querySelector('button[aria-label="Tap to speak"]')).toBeTruthy();
  });

  it('switches back to Assistant and persists it', () => {
    const { rerender } = renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    expect(localStorage.getItem('jarvis.voiceViewMode')).toBe('face');
    fireEvent.click(screen.getByRole('button', { name: 'Assistant' }));
    expect(localStorage.getItem('jarvis.voiceViewMode')).toBeNull();

    rerender(<VoiceAssistantOverlay isOpen={false} onClose={vi.fn()} />);

    const { container } = render(<VoiceAssistantOverlay isOpen onClose={vi.fn()} />);
    expect(localStorage.getItem('jarvis.voiceViewMode')).toBeNull();
    expect(container.querySelector('[data-testid="voice-primary"]')).toBeTruthy();
  });
});

describe('Jarvis Face hero head', () => {
  it('renders a hero-sized JarvisHead with live state and level props', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    const head = screen.getByRole('img', { name: 'Jarvis, ready' });
    expect(head.getAttribute('data-face-state')).toBe('idle');

    emit({ type: 'state', text: 'listening' });
    emit({ type: 'level', level: 72 });
    expect(screen.getByRole('img', { name: 'Jarvis, listening' })).toBeInTheDocument();
  });

  it('sizes the hero head to 224px on narrow screens', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    const head = screen.getByRole('img', { name: 'Jarvis, ready' });
    expect(head.getAttribute('width')).toBe('224');
    expect(head.getAttribute('height')).toBe('224');
  });

  it('sizes the hero head to 268px when the viewport matches sm+', () => {
    setMatchMedia(true, false);
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    const head = screen.getByRole('img', { name: 'Jarvis, ready' });
    expect(head.getAttribute('width')).toBe('268');
  });

  it('shows reactive pulsing rings when listening or speaking', () => {
    const { container } = renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    expect(container.querySelectorAll('.h-40')).toHaveLength(0);

    emit({ type: 'state', text: 'listening' });
    expect(container.querySelectorAll('.h-40')).toHaveLength(3);

    emit({ type: 'state', text: 'speaking' });
    expect(container.querySelectorAll('.h-40')).toHaveLength(3);

    emit({ type: 'state', text: 'idle' });
    expect(container.querySelectorAll('.h-40')).toHaveLength(0);
  });

  it('omits the pulsing rings under prefers-reduced-motion', () => {
    setMatchMedia(false, true);
    const { container } = renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    emit({ type: 'state', text: 'listening' });
    expect(container.querySelectorAll('.h-40')).toHaveLength(0);
  });
});

describe('tap-the-face primary action (both modes)', () => {
  it('face mode: idle head tap starts listening', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    start.mockClear();
    const head = screen.getByRole('img', { name: 'Jarvis, ready' });
    fireEvent.click(head.closest('button')!);
    expect(start).toHaveBeenCalledWith({ wake: false });
    expect(screen.getByTestId('voice-primary').getAttribute('aria-label')).toContain('Done speaking');
  });

  it('face mode: listening head tap finishes the turn', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    emit({ type: 'state', text: 'listening' });
    finish.mockClear();
    const head = screen.getByRole('img', { name: 'Jarvis, listening' });
    fireEvent.click(head.closest('button')!);
    expect(finish).toHaveBeenCalled();
  });

  it('face mode: thinking head tap cancels', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    emit({ type: 'state', text: 'thinking' });
    stop.mockClear();
    const head = screen.getByRole('img', { name: 'Jarvis, thinking' });
    fireEvent.click(head.closest('button')!);
    expect(stop).toHaveBeenCalled();
  });

  it('face mode: speaking head tap stops speaking', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    emit({ type: 'state', text: 'speaking' });
    stopSpeaking.mockClear();
    const head = screen.getByRole('img', { name: 'Jarvis, speaking' });
    fireEvent.click(head.closest('button')!);
    expect(stopSpeaking).toHaveBeenCalled();
  });

  it('assistant mode: the 152px head is tappable and starts listening', () => {
    renderOverlay();
    start.mockClear();
    const head = screen.getByRole('img', { name: 'Jarvis, ready' });
    fireEvent.click(head.closest('button')!);
    expect(start).toHaveBeenCalledWith({ wake: false });
    expect(screen.getByRole('img', { name: 'Jarvis, listening' })).toBeInTheDocument();
    const listeningHead = screen.getByRole('img', { name: 'Jarvis, listening' });
    expect(listeningHead.getAttribute('width')).toBe('152');
  });
});

describe('captions, typing toggle, errors and close in both modes', () => {
  it('face mode shows the heard caption below the face', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    emit({ type: 'partial', text: 'turn on the lights' });
    expect(screen.getByText('turn on the lights')).toBeInTheDocument();
  });

  it('face mode shows Tap face to speak when nothing heard yet', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    expect(screen.getByText('Tap face to speak')).toBeInTheDocument();
  });

  it('face mode shows the error banner', () => {
    renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    emit({ type: 'error', text: 'This device will not open the microphone.' });
    expect(screen.getByText('This device will not open the microphone.')).toBeInTheDocument();
  });

  it('assistant mode keeps the scrolling transcript and typing flow', () => {
    renderOverlay();
    const transcript = screen.getByTestId('voice-transcript');
    expect(transcript.className).toContain('overflow-y-auto');
    fireEvent.click(screen.getByLabelText('Type instead'));
    expect(stop).toHaveBeenCalled();
    expect(screen.getByLabelText('Ask in writing')).toBeTruthy();
  });

  it('assistant mode shows the error banner', () => {
    renderOverlay();
    emit({ type: 'error', text: 'I did not hear anything.' });
    expect(screen.getByText('I did not hear anything.')).toBeInTheDocument();
  });

  it('close cleanup runs in face mode', () => {
    const { onClose } = renderOverlay();
    fireEvent.click(screen.getByRole('button', { name: 'Jarvis Face' }));
    fireEvent.click(screen.getByLabelText('Close'));
    expect(stop).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it('close cleanup runs in assistant mode', () => {
    const { onClose } = renderOverlay();
    fireEvent.click(screen.getByLabelText('Close'));
    expect(stop).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });
});
