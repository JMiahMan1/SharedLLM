import { afterEach, describe, expect, it, vi } from 'vitest';
import { keysFor, listenToPhoneKeyboard, writesWords } from '../lib/phoneKeyboard';

describe('typing with a phone keyboard', () => {
  it('sends what was typed and what was taken back', () => {
    expect(keysFor('', 'l')).toBe('l');
    expect(keysFor('l', 'ls')).toBe('s');
    expect(keysFor('dock', 'docker')).toBe('er');
    expect(keysFor('lss', 'ls')).toBe('\x7f');
  });

  it('does not listen to corrections, but keeps the space after them', () => {
    expect(keysFor('ls', 'is')).toBe('');
    expect(keysFor('cd', 'CD')).toBe('');
    expect(keysFor('ls', 'is ')).toBe(' ');
  });

  it('knows an Android phone', () => {
    expect(writesWords('Mozilla/5.0 (Linux; Android 15; Pixel 9) Chrome/140')).toBe(true);
    expect(writesWords('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/140')).toBe(false);
  });
});

describe('in front of the terminal', () => {
  const stops: (() => void)[] = [];
  afterEach(() => {
    stops.splice(0).forEach((stop) => stop());
    document.body.innerHTML = '';
  });
  function open() {
    const box = document.createElement('div');
    const field = document.createElement('textarea');
    box.append(field);
    document.body.append(box);
    let shell = '';
    const xterm = vi.fn();
    for (const name of ['compositionend', 'input', 'keydown']) field.addEventListener(name, xterm);
    stops.push(listenToPhoneKeyboard(box, (keys) => { shell += keys; }));
    // The pretend browser of these tests drops `data` of a CompositionEvent.
    const compose = (name: string, data: string) => field.dispatchEvent(Object.defineProperty(new CompositionEvent(name, { bubbles: true }), 'data', { value: data }));
    const input = (inputType: string, data: string | null = null) => field.dispatchEvent(new InputEvent('input', { inputType, data, bubbles: true }));
    return { compose, input, xterm, field, shell: () => shell };
  }

  it('ls stays ls and cd stays cd, whatever the keyboard makes of them', () => {
    const { compose, input, shell, xterm } = open();
    for (const [typed, made] of [['ls', 'is'], ['cd', 'CD']]) {
      compose('compositionstart', '');
      compose('compositionupdate', typed[0]);
      input('insertCompositionText', typed[0]);
      compose('compositionupdate', typed);
      input('insertCompositionText', typed);
      compose('compositionupdate', made);
      compose('compositionend', made);
      input('insertText', ' ');
    }
    input('insertLineBreak');
    expect(shell()).toBe('ls cd \r');
    expect(xterm).not.toHaveBeenCalled();
  });

  it('takes letters back, and leaves real keys to the terminal', () => {
    const { compose, input, field, shell, xterm } = open();
    compose('compositionstart', '');
    compose('compositionupdate', 'lss');
    compose('compositionupdate', 'ls');
    compose('compositionend', 'ls');
    input('deleteContentBackward');
    expect(shell()).toBe('lss\x7f\x7f');
    field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', keyCode: 9, bubbles: true }));
    expect(xterm).toHaveBeenCalledTimes(1);
  });
});
