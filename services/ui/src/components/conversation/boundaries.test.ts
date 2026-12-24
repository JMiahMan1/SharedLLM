import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * These parts are shared by the family chat and the private one, whose data
 * must never meet: so they may not know a server, a key or a store. Whatever
 * they show and do comes in as props.
 */
const files = readdirSync(__dirname).filter((name) => /\.tsx?$/.test(name) && !name.includes('.test.'));
const FORBIDDEN = /services\/api|privateChatCrypto|privateChatSession|\/store|\/pages\/|beloved|react-query|ChatPanel|PrivateChatThread|MessageThread/i;

describe('shared chat parts', () => {
  it.each(files)('%s knows no server, key or store', (name) => {
    const source = readFileSync(join(__dirname, name), 'utf8');
    const imports = [...source.matchAll(/(?:from|import\()\s*['"]([^'"]+)['"]/g)].map((m) => m[1]);
    expect(imports.filter((path) => FORBIDDEN.test(path))).toEqual([]);
  });

  it('both chats draw their messages with the same bubble', () => {
    for (const chat of ['MessageThread.tsx', 'PrivateChatThread.tsx'])
      expect(readFileSync(join(__dirname, '../chat', chat), 'utf8')).toContain('<MessageBubble');
  });
});
