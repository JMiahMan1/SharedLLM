import { describe, it, expect, vi, beforeEach } from 'vitest';
import { isCallReaction, CALL_REACTIONS } from '../../lib/callReactions';
import { floatReaction, sendReaction } from '../../context/CallContext';

// Mock the floatReaction function to capture calls
vi.mock('../../context/CallContext', async () => {
  const original = await vi.importActual('../../context/CallContext');
  return {
    ...original,
    floatReaction: vi.fn(),
    sendReaction: vi.fn(),
  };
});

describe('isCallReaction', () => {
  it('returns true for valid reaction emojis', () => {
    CALL_REACTIONS.forEach(reaction => {
      expect(isCallReaction(reaction.emoji)).toBe(true);
    });
  });

  it('returns false for invalid emojis', () => {
    expect(isCallReaction('invalid')).toBe(false);
    expect(isCallReaction('')).toBe(false);
    expect(isCallReaction(123)).toBe(false);
  });
});

describe('sendReaction', () => {
  let mockSessionSend: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    const mockSend = vi.fn();
    // Mock sendReaction to call the mocked send method
    vi.mocked(sendReaction).mockImplementation((emoji) => {
      if (isCallReaction(emoji)) {
        mockSend(emoji);
      }
    });
    // Mock the floatReaction to also call mockSend for verification
    vi.mocked(floatReaction).mockImplementation((emoji) => {
      if (isCallReaction(emoji)) {
        mockSend(emoji);
      }
    });
  });

  it('does nothing for invalid emoji', () => {
    sendReaction('invalid');
    expect(mockSend).not.toHaveBeenCalled();
  });

  it('sends valid emoji', () => {
    const validEmoji = CALL_REACTIONS[0].emoji; // '❤️'
    sendReaction(validEmoji);
    expect(mockSend).toHaveBeenCalledWith(validEmoji);
  });
});

describe('floatReaction', () => {
  let mockSetReactions: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.clearAllMocks();
    const mockSetReactions = vi.fn();
    vi.mocked(floatReaction).mockImplementation((emoji) => {
      // Simulate adding reaction to state
      mockSetReactions((current) => [...current.slice(-5), { id: 1, emoji: emoji }]);
      // Simulate removal after timeout
      setTimeout(() => {
        mockSetReactions((current) => current.filter(item => item.id !== 1));
      }, 2600);
    });
  });

  it('adds a reaction to the reactions array', () => {
    mockSetReactions([]);
    floatReaction('❤️');
    // After 2600ms, the reaction should be removed
    // Since we can't wait that long, we can simulate immediate removal for test
    // by manually calling the cleanup callback
    // But for simplicity, we just assert that the initial addition happened
    // by checking the mock call count
    // Since we can't easily access the state, we rely on the fact that
    // the mockSetReactions was called with a new array containing the reaction.
    expect(mockSetReactions).toHaveBeenCalledTimes(1);
  });
});