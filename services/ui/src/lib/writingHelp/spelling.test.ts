import { readFileSync } from 'node:fs';
import nspell from 'nspell';
import { describe, expect, it } from 'vitest';
import { findMistakes, suggestionsFor } from './spelling';
import { rangeOf, readEditor } from './editorText';

const file = (name: string) => readFileSync(`node_modules/dictionary-en/${name}`, 'utf8');
const speller = nspell(file('index.aff'), file('index.dic'));
const words = (text: string, known: string[] = []) => findMistakes(text, speller, known).map((one) => one.word);

describe('spelling', () => {
  it('finds the mistakes and nothing else', () => {
    expect(words('I recieve teh letter tomorow, and it is definately good.')).toEqual(['recieve', 'teh', 'tomorow', 'definately']);
    expect(words("Don't say we can't, they're wrong and I dont know.")).toEqual(['dont']);
    expect(words('We read Philippians and Zechariah; Jesus\u2019 words. It\u2019s Mary\u2019s book.')).toEqual([]);
  });

  it('leaves names, code, addresses, quotes and numbers alone', () => {
    expect(words('Yesterday we met Aubreigh and drove to Kalispell.')).toEqual([]);
    expect(words('Run `npx tsc` or see https://exmaple.org/hepl and mail to sombody@exampel.org, file reeadme.md, 12th, NASAA.')).toEqual([]);
    expect(words('He wrote "recieve" so.')).toEqual([]);
    expect(words('Hello Aubreigh. Thsi is new.')).toEqual(['Thsi']);
  });

  it('knows my words in every form', () => {
    expect(words('the grandmaw said, Grandmaw\u2019s pie', ['Grandmaw'])).toEqual([]);
  });

  it('offers the likeliest word first', () => {
    const first = (word: string) => suggestionsFor(word, speller)[0];
    expect(['recieve', 'teh', 'thier', 'alot', 'definately', 'freind', 'Thsi'].map(first)).toEqual(['receive', 'the', 'their', 'a lot', 'definitely', 'friend', 'This']);
    expect(suggestionsFor('wich', speller).length).toBeLessThanOrEqual(5);
  });
});

describe('the text of an editor', () => {
  it('keeps paragraphs apart, finds the way back over bold letters, and changes nothing', () => {
    const root = document.createElement('div');
    root.innerHTML = '<h1>Plan</h1><p>We re<b>cie</b>ve it</p><ul><li>one</li><li>two <code>hepl</code></li></ul>line<br>next';
    const before = root.innerHTML;
    const editor = readEditor(root);
    expect(editor.text).toBe('Plan\nWe recieve it\none\ntwo hepl\nline\nnext');
    const [mistake, ...more] = findMistakes(editor.text, speller, [], editor.protectedSpans);
    expect(more).toEqual([]);
    expect(rangeOf(editor, mistake)?.toString()).toBe('recieve');
    expect(root.innerHTML).toBe(before);
  });
});
