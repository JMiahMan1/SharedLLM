/**
 * What a reply looks like on screen: the words, without the markdown the model
 * wrapped them in. `**72°F**` reads as "72°F" out loud, and it should read that
 * way on the sheet too.
 */
export function cleanVoiceDisplayText(text: string): string {
  return text
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/\*([^*]+)\*/g, '$1')
    .replace(/`([^`]*)`/g, '$1');
}
