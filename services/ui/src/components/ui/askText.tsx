import { createRoot } from 'react-dom/client';
import AskTextDialog, { type AskTextOptions } from './AskTextDialog';

/** A line of text from the person, or null when they cancel: `window.prompt` in the app's own look. */
export function askText(options: AskTextOptions): Promise<string | null> {
  return new Promise((resolve) => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const root = createRoot(host);
    let answered = false;
    const answer = (text: string | null) => {
      if (answered) return;
      answered = true;
      root.unmount();
      host.remove();
      resolve(text);
    };
    root.render(<AskTextDialog {...options} answer={answer} />);
  });
}
