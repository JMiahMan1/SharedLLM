import { describe, expect, it, beforeEach } from 'vitest';
import { clearStagedShareText, peekStagedShareText, stageShareText, takeStagedShareText } from './shareTargetHandoff';

describe('share target handoff', () => {
  beforeEach(() => {
    clearStagedShareText();
  });

  it('stages text for a conversation and takes it once', () => {
    stageShareText('room1', 'hello');
    expect(peekStagedShareText()).toEqual({ token: 'room1', text: 'hello' });
    expect(takeStagedShareText('room1')).toBe('hello');
    expect(takeStagedShareText('room1')).toBeNull();
  });

  it('does not take text staged for a different conversation', () => {
    stageShareText('room1', 'hello');
    expect(takeStagedShareText('room2')).toBeNull();
    expect(takeStagedShareText('room1')).toBe('hello');
  });

  it('clears staged text on cancel', () => {
    stageShareText('room1', 'hello');
    clearStagedShareText();
    expect(peekStagedShareText()).toBeNull();
  });

  it('ignores empty staging', () => {
    stageShareText('', 'hello');
    stageShareText('room1', '');
    expect(peekStagedShareText()).toBeNull();
  });
});
