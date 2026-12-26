/** Runs the grammar checker (Harper) on the device, away from the typing. Nothing written here leaves it. */
import { createBinaryModuleFromUrl, Dialect, LocalLinter, SuggestionKind } from 'harper.js';
import { grammarMistakes, type Remark } from './grammar';
import type { Span } from './spelling';

export interface GrammarRequest {
  id: number;
  /** The checker's own file (20 MB, 8 on the way), fetched once and kept by the browser. */
  file: string;
  text: string;
  protectedSpans: Span[];
}

let checker: Promise<LocalLinter> | null = null;

function linter(file: string) {
  checker ??= (async () => {
    const made = new LocalLinter({ binary: createBinaryModuleFromUrl(file, 'slim'), dialect: Dialect.American });
    await made.setup();
    return made;
  })();
  // Not there (no network): asked for again after a minute, not at every pause in the typing.
  checker.catch(() => { setTimeout(() => { checker = null; }, 60_000); });
  return checker;
}

self.onmessage = async ({ data }: MessageEvent<GrammarRequest>) => {
  try {
    const found = await (await linter(data.file)).organizedLints(data.text, { language: 'plaintext' });
    const remarks = Object.entries(found).flatMap(([rule, lints]) => lints.map((lint): Remark => {
      const span = lint.span();
      const words = lint.get_problem_text();
      return {
        start: span.start, end: span.end, rule, kind: lint.lint_kind(), message: lint.message(),
        instead: lint.suggestions().map((one) => {
          if (one.kind() === SuggestionKind.Remove) return '';
          return one.kind() === SuggestionKind.InsertAfter ? words + one.get_replacement_text() : one.get_replacement_text();
        }),
      };
    }));
    self.postMessage({ id: data.id, result: grammarMistakes(data.text, remarks, data.protectedSpans) });
  } catch (error) {
    self.postMessage({ id: data.id, error: String(error) });
  }
};
