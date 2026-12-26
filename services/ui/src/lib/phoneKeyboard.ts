/**
 * Typing into the terminal with a phone's keyboard.
 *
 * A phone keyboard does not press keys, it writes words: while a word is being
 * typed it can still change it, and when the word ends it "corrects" it. xterm
 * waits for the finished word, so `ls` reached the shell as `is` and `cd` as
 * `CD`. Here every letter goes to the shell the moment it is typed, and what
 * the keyboard makes of the word afterwards is not listened to.
 */
const BACKSPACE = '\x7f';

/** What has to be typed so that the shell has `now` after it already got `sent`. */
export function keysFor(sent: string, now: string): string {
  if (now.startsWith(sent)) return now.slice(sent.length);
  if (sent.startsWith(now)) return BACKSPACE.repeat([...sent.slice(now.length)].length);
  // The keyboard put another word there: a correction, not something typed. A space that ends the word was.
  return /\s$/.test(now) && !/\s$/.test(sent) ? ' ' : '';
}

/** Phones and tablets with Android write words; everywhere else keys are keys. */
export function writesWords(userAgent: string = navigator.userAgent): boolean {
  return /Android/i.test(userAgent);
}

/**
 * Listen to the keyboard in front of xterm. `box` holds xterm's text field.
 * `send` gets the keys. Returns how to stop.
 */
export function listenToPhoneKeyboard(box: HTMLElement, send: (keys: string) => void): () => void {
  let sent = '';
  let composing = false;
  let settled = 0;
  /** A real key (a keyboard plugged into the tablet) is down: xterm sends that one. */
  let real = false;

  const field = (event: Event) => (event.target instanceof HTMLTextAreaElement ? event.target : null);
  const empty = (target: HTMLTextAreaElement) => {
    // With nothing in the field the keyboard has no earlier word to go back to and "correct".
    clearTimeout(settled);
    settled = window.setTimeout(() => {
      if (!composing) target.value = '';
    }, 0);
  };
  const pass = (keys: string) => {
    if (keys) send(keys.replace(/\n/g, '\r'));
  };

  const start = (event: Event) => {
    if (!field(event)) return;
    event.stopPropagation();
    composing = true;
    sent = '';
  };
  const update = (event: Event) => {
    if (!field(event)) return;
    event.stopPropagation();
    const now = (event as CompositionEvent).data ?? '';
    pass(keysFor(sent, now));
    sent = now;
  };
  const end = (event: Event) => {
    const target = field(event);
    if (!target) return;
    event.stopPropagation();
    const now = (event as CompositionEvent).data ?? '';
    if (now) pass(keysFor(sent, now)); // nothing: the word was left as it stands
    composing = false;
    sent = '';
    empty(target);
  };
  const input = (event: Event) => {
    const target = field(event);
    if (!target) return;
    event.stopPropagation();
    if (composing) return; // compositionupdate has said it already
    if (real) return empty(target);
    const { inputType, data } = event as InputEvent;
    if (inputType === 'insertText' || inputType === 'insertCompositionText') pass(data ?? '');
    else if (inputType === 'insertLineBreak' || inputType === 'insertParagraph') pass('\r');
    else if (inputType.startsWith('deleteContentBackward')) pass(BACKSPACE);
    empty(target);
  };
  const key = (event: Event) => {
    const pressed = event as KeyboardEvent;
    // 229: "the keyboard is writing". The letters come with the events above; real keys go on to xterm.
    if (!field(event)) return;
    const writing = pressed.keyCode === 229 || pressed.isComposing;
    if (event.type !== 'keypress') real = event.type === 'keydown' && !writing;
    if (writing) event.stopPropagation();
  };

  const listeners: [string, (event: Event) => void][] = [
    ['compositionstart', start], ['compositionupdate', update], ['compositionend', end],
    ['input', input], ['keydown', key], ['keyup', key], ['keypress', key],
  ];
  for (const [name, listener] of listeners) box.addEventListener(name, listener, true);
  return () => {
    clearTimeout(settled);
    for (const [name, listener] of listeners) box.removeEventListener(name, listener, true);
  };
}
