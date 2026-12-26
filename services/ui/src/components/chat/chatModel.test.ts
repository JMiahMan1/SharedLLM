import { describe, expect, it } from 'vitest';
import {
  asksJarvis,
  dayLabel,
  drawGameRunning,
  gameRunning,
  isAssistant,
  isFromJarvis,
  receiptFor,
  splitRichText,
  groupIntoRuns,
  isEmojiOnly,
  isMine,
  previewLine,
  reactionCounts,
  sortMessages,
  isHiddenUpdate,
  newestMessageId,
  reactorNames,
  toggleReaction,
  linkToPreview,
  messageLink,
  plainText,
  withoutPreview,
  type TalkMessage,
} from './chatModel';

const me = new Set(['alex']);
const at = (iso: string) => Math.floor(new Date(iso).getTime() / 1000);

describe('chat model', () => {
  it('reads history oldest-first although Talk sends it newest-first', () => {
    const sorted = sortMessages([
      { id: 3, timestamp: 30 },
      { id: 1, timestamp: 10 },
      { id: 2, timestamp: 20 },
    ]);
    expect(sorted.map((m) => m.id)).toEqual([1, 2, 3]);
  });

  it('knows your own messages by Nextcloud actor id, not display name', () => {
    expect(isMine({ actor_id: 'Alex', actor_display_name: 'Dad' }, me)).toBe(true);
    expect(isMine({ actor_id: 'sam', actor_display_name: 'Alex' }, me)).toBe(false);
    expect(isMine({ pending: 'sending' }, new Set())).toBe(true);
  });

  it('groups a burst from one sender and splits after a pause or a new sender', () => {
    const t = at('2026-10-07T18:00:00');
    const msgs: TalkMessage[] = [
      { id: 1, actor_id: 'sam', timestamp: t },
      { id: 2, actor_id: 'sam', timestamp: t + 30 },
      { id: 3, actor_id: 'alex', timestamp: t + 60 },
      { id: 4, actor_id: 'alex', timestamp: t + 60 + 6 * 60 },
    ];
    const runs = groupIntoRuns(msgs, me);
    expect(runs.map((r) => r.messages.map((m) => m.id))).toEqual([[1, 2], [3], [4]]);
    expect(runs.map((r) => r.mine)).toEqual([false, true, true]);
  });

  it('labels days the way a messenger does', () => {
    const now = new Date('2026-10-07T12:00:00');
    expect(dayLabel(at('2026-10-07T08:00:00'), now)).toBe('Today');
    expect(dayLabel(at('2026-10-06T23:00:00'), now)).toBe('Yesterday');
  });

  it('draws only short emoji-only messages large', () => {
    expect(isEmojiOnly('🎉')).toBe(true);
    expect(isEmojiOnly('👍👍👍')).toBe(true);
    expect(isEmojiOnly('👍👍👍👍')).toBe(false);
    expect(isEmojiOnly('ok 👍')).toBe(false);
  });

  it('prefixes the inbox preview with who said it', () => {
    expect(previewLine({ token: 'a', display_name: 'Family', type: 2, last_message: 'Dinner?', last_message_actor: 'Sam Rivera', last_message_actor_id: 'sam' }, me)).toBe('Sam: Dinner?');
    expect(previewLine({ token: 'a', display_name: 'Family', type: 2, last_message: 'Yes', last_message_actor_id: 'alex' }, me)).toBe('You: Yes');
    expect(previewLine({ token: 'b', display_name: 'Sam', type: 1, last_message: 'Hi', last_message_actor: 'Sam', last_message_actor_id: 'sam' }, me)).toBe('Hi');
  });

  it('counts reactions from every shape Talk returns', () => {
    expect(reactionCounts({ '👍': 2 })).toEqual({ '👍': 2 });
    expect(reactionCounts({ '❤️': [{ actorId: 'a' }, { actorId: 'b' }] })).toEqual({ '❤️': 2 });
    expect(reactionCounts([{ reaction: '🎉' }, { reaction: '🎉' }])).toEqual({ '🎉': 2 });
    expect(reactionCounts(undefined)).toEqual({});
  });

  it('toggles only my reaction: a second person adds to the count, taking mine back leaves theirs', () => {
    const theirs = { reactions: { '👍': 1 }, reactions_self: [] as string[] };
    const added = toggleReaction(theirs, '👍');
    expect(added).toEqual({ reactions: { '👍': 2 }, reactions_self: ['👍'], adding: true });
    const removed = toggleReaction(added, '👍');
    expect(removed).toEqual({ reactions: { '👍': 1 }, reactions_self: [], adding: false });
    // My last one goes away entirely, and a different emoji is its own chip.
    expect(toggleReaction({ reactions: { '🎉': 1 }, reactions_self: ['🎉'] }, '🎉').reactions).toEqual({});
    expect(toggleReaction({ reactions: { '🎉': 1 } }, '❤️').reactions).toEqual({ '🎉': 1, '❤️': 1 });
  });

  it('keeps reaction updates out of the feed but still counts their ids', () => {
    const update: TalkMessage = { id: 12, message_type: 'system', system_message: 'reaction', message: '👍' };
    expect(isHiddenUpdate(update)).toBe(true);
    expect(isHiddenUpdate({ id: 13, message_type: 'system', system_message: 'call_joined' })).toBe(false);
    expect(isHiddenUpdate({ id: 14, message_type: 'comment', message: 'reaction' })).toBe(false);
    expect(newestMessageId({ detail: { messages: [], last_id: 12 } })).toBe(12);
    expect(newestMessageId({ detail: { messages: [{ id: 3 }, { id: 9 }] } })).toBe(9);
    expect(newestMessageId(undefined)).toBe(0);
  });

  it('names who reacted, me first as You', () => {
    expect(
      reactorNames(
        [
          { actor_type: 'users', actor_id: 'sam', display_name: 'Sam' },
          { actor_type: 'users', actor_id: 'Alex', display_name: 'Alex' },
        ],
        me,
      ),
    ).toEqual(['You', 'Sam']);
  });

  it('fills placeholders: a file becomes an attachment, a mention a chip, a URL a link', () => {
    const parts = splitRichText('Hi {mention-user1}, see {file} at https://example.com/x.', {
      'mention-user1': { type: 'user', id: 'sam', name: 'Sam' },
      file: { type: 'file', id: '9', name: 'a.jpg', mimetype: 'image/jpeg' },
    });
    expect(parts.map((p) => p.kind)).toEqual(['text', 'mention', 'text', 'file', 'text', 'link', 'text']);
    expect(parts[5]).toMatchObject({ href: 'https://example.com/x' });
  });

  it('shows a file sent with a caption, whose text has no placeholder', () => {
    const file = { type: 'file', id: '9', name: 'song.wav', mimetype: 'audio/wav' };
    expect(splitRichText('Our new song', { file })).toEqual([{ kind: 'file', file }, { kind: 'text', text: 'Our new song' }]);
    expect(splitRichText('{file}', { file })).toEqual([{ kind: 'file', file }]);
  });

  it('knows a Jarvis answer and a Jarvis question', () => {
    expect(isAssistant({ message: 'Hi\n\n```jarvis-envelope\n{"kind":"assistant","title":"Jarvis"}\n```jarvis-envelope' })).toBe(true);
    expect(isAssistant({ message: 'Hi' })).toBe(false);
    expect(isMine({ actor_id: 'alex', message: 'A\n\n```jarvis-envelope\n{"kind":"assistant","title":"Jarvis"}\n```jarvis-envelope' }, me)).toBe(false);
    expect(asksJarvis('  @jarvis hi')).toBe(true);
    expect(asksJarvis('hi @Jarvis')).toBe(false);
  });

  it('says Sent until everyone has read it, then Read', () => {
    expect(receiptFor({ id: 10 }, 9)).toBe('sent');
    expect(receiptFor({ id: 10 }, 10)).toBe('read');
    expect(receiptFor({ id: 'local-1', pending: 'sending' }, 99)).toBe('sending');
  });

  it('previews attachments and Jarvis answers readably in the inbox', () => {
    expect(previewLine({ token: 'a', display_name: 'Fam', type: 2, last_message: '{file}', last_message_actor: 'Sam', last_message_actor_id: 'sam' }, me)).toBe('Sam: 📎 Attachment');
    expect(previewLine({ token: 'a', display_name: 'Fam', type: 2, last_message: 'Tacos\n\n```jarvis-envelope\n{"kind":"assistant","title":"Jarvis"}\n```jarvis-envelope', last_message_actor_id: 'alex' }, me)).toBe('Jarvis: Tacos');
  });

  it('tells a running family game from a finished one by the newest game line', () => {
    const card = '\n\n```jarvis-envelope\n{"kind":"game","title":"Correct!"}\n```jarvis-envelope';
    const msg = (id: number, message: string): TalkMessage => ({ id, timestamp: id, message, actor_id: 'jarvis' });
    // Newest-first, the order the server hands the feed over in.
    expect(gameRunning([msg(2, 'ok'), msg(1, '🧠 Trivia - question 1 of 10\nWhat?')])).toBe(true);
    expect(gameRunning([msg(3, '✅ Kiddo got it!\n\n🏆 Game over! Kiddo 3 ⭐' + card), msg(1, '🧠 Trivia - question 10 of 10')])).toBe(false);
    expect(gameRunning([msg(2, 'Not a pair' + card)])).toBe(true);
    expect(gameRunning([msg(1, '🎨 Draw & Guess - round 1 of 6\nMia is drawing. Paper and pencil, go!\nWord: ________ (8 letters)')])).toBe(true);
    expect(drawGameRunning([msg(1, '🎨 Draw & Guess - round 1 of 6\nMia is drawing.')])).toBe(true);
    expect(drawGameRunning([msg(2, '🏆 Game over!'), msg(1, '🎨 Draw & Guess - round 1 of 6')])).toBe(false);
    expect(drawGameRunning([msg(1, '🧠 Trivia - question 1 of 10')])).toBe(false);
    expect(gameRunning([msg(1, 'hello'), msg(2, 'dinner at six')])).toBe(false);
    // Stopped by a player (the Stop game button, or "stop the game" typed): the bar goes.
    const stopped = '🛑 Game over. alex stopped it. Final board: Kiddo 1 ⭐\n\n```jarvis-envelope\n{"kind":"game","title":"Game over"}\n```jarvis-envelope';
    expect(gameRunning([msg(3, stopped), msg(1, '🧠 Trivia - question 4 of 10')])).toBe(false);
  });

  it('treats game posts as Jarvis even when a family member account carried them', () => {
    const game = '\u2705 Sam got it!\n\n```jarvis-envelope\n{"kind":"game","title":"Correct!","from":"jarvis"}\n```jarvis-envelope';
    const prompt = '\ud83e\udde0 Trivia\n\n```jarvis-envelope\n{"kind":"assistant","title":"Jarvis"}\n```jarvis-envelope';
    const sharedCard = 'I won!\n\n```jarvis-envelope\n{"kind":"game","title":"Trivia champ"}\n```jarvis-envelope';
    const sam = new Set(['sam']);
    expect(isFromJarvis({ id: 1, message: game, actor_id: 'sam' })).toBe(true);
    expect(isMine({ id: 1, message: game, actor_id: 'sam' }, sam)).toBe(false);
    expect(isFromJarvis({ id: 2, message: prompt, actor_id: 'alex' })).toBe(true);
    expect(isFromJarvis({ id: 3, message: 'hi', actor_id: 'jarvis' })).toBe(true);
    // A card a person shares themselves stays theirs.
    expect(isFromJarvis({ id: 4, message: sharedCard, actor_id: 'sam' })).toBe(false);
    expect(groupIntoRuns([{ id: 1, message: game, actor_id: 'sam', timestamp: 1 }], sam)[0].author).toBe('Jarvis');
  });

  it('gives a message the card of its first link, unless its writer left it out', () => {
    expect(linkToPreview('See https://a.example/1. And https://b.example/2')).toBe('https://a.example/1');
    expect(linkToPreview('no address here')).toBeNull();
    // A page of this app itself has nothing to preview.
    expect(linkToPreview(`${window.location.origin}/family`)).toBeNull();
    const quiet = withoutPreview('See https://a.example/1.', 'https://a.example/1');
    expect(quiet).toBe('See <https://a.example/1>.');
    expect(linkToPreview(quiet)).toBeNull();
    // The marks are never shown, neither in the thread nor in a list or a quote.
    expect(splitRichText(quiet, {})).toEqual([
      { kind: 'text', text: 'See ' }, { kind: 'link', text: 'https://a.example/1', href: 'https://a.example/1', quiet: true }, { kind: 'text', text: '.' },
    ]);
    expect(plainText(quiet)).toBe('See https://a.example/1.');
    // Marked once, however often it is asked; the other link keeps its card.
    expect(withoutPreview(quiet, 'https://a.example/1')).toBe(quiet);
    expect(linkToPreview(withoutPreview('https://a.example/1 https://b.example/2', 'https://a.example/1'))).toBe('https://b.example/2');
    expect(messageLink({ id: 1, message: 'https://a.example/1', deleted: true } as TalkMessage)).toBeNull();
  });
});
