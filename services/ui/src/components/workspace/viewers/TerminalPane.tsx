import { useCallback, useEffect, useRef, useState } from 'react';
import { Terminal as XTerm } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import { storageGetSync } from '../../../lib/storage';
import { gatewaySocketUrl } from '../../../lib/serverUrl';
import type { Workspace } from '../../../services/api';
import { listenToPhoneKeyboard, writesWords } from '../../../lib/phoneKeyboard';
import '@xterm/xterm/css/xterm.css';

interface TerminalPaneProps {
  workspace: Workspace;
}

/** Keys a phone's keyboard does not have. `app` is what a full-screen program (vim, less) wants instead. */
const EXTRA_KEYS: { label: string; name: string; keys: string; app?: string }[] = [
  { label: 'Esc', name: 'Escape', keys: '\x1b' },
  { label: 'Tab', name: 'Tab', keys: '\t' },
  { label: '\u2191', name: 'Up', keys: '\x1b[A', app: '\x1bOA' },
  { label: '\u2193', name: 'Down', keys: '\x1b[B', app: '\x1bOB' },
  { label: '\u2190', name: 'Left', keys: '\x1b[D', app: '\x1bOD' },
  { label: '\u2192', name: 'Right', keys: '\x1b[C', app: '\x1bOC' },
  { label: '/', name: 'Slash', keys: '/' },
  { label: '-', name: 'Dash', keys: '-' },
  { label: '|', name: 'Pipe', keys: '|' },
  { label: '~', name: 'Tilde', keys: '~' },
];

/** What Ctrl makes of a letter: Ctrl and C is 3. */
const withCtrl = (keys: string) => (/^[a-z@[\\\]^_]$/i.test(keys) ? String.fromCharCode(keys.toUpperCase().charCodeAt(0) & 31) : keys);

interface ContextMenuState {
  visible: boolean;
  x: number;
  y: number;
}

type MenuItem = {
  label: string;
  shortcut?: string;
  disabled?: boolean;
  danger?: boolean;
  action: () => void;
};

export function TerminalPane({ workspace }: TerminalPaneProps) {
  const ref = useRef<HTMLDivElement>(null);
  const termRef = useRef<XTerm | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const [menuPos, setMenuPos] = useState<ContextMenuState>({
    visible: false,
    x: 0,
    y: 0,
  });
  const [menuItems, setMenuItems] = useState<MenuItem[]>([]);
  const menuLeaveRef = useRef(false);
  const ctrlRef = useRef(false);
  const [ctrl, setCtrl] = useState(false);
  /** Counts up to open a new session after one has ended. */
  const [session, setSession] = useState(0);
  const [ended, setEnded] = useState(false);
  const holdCtrl = useCallback((on: boolean) => {
    ctrlRef.current = on;
    setCtrl(on);
  }, []);

  // Close menu when clicking outside
  useEffect(() => {
    const handleClick = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) {
        setMenuPos(prev => ({ ...prev, visible: false }));
      }
    };
    if (menuPos.visible) {
      document.addEventListener('mousedown', handleClick);
    }
    return () => document.removeEventListener('mousedown', handleClick);
  }, [menuPos.visible]);

  // The context menu stays open until the pointer leaves it or the user
  // clicks elsewhere; do not auto-close it after opening.

  const handleMenuMouseLeave = useCallback(() => {
    menuLeaveRef.current = true;
    setTimeout(() => {
      if (menuLeaveRef.current) {
        setMenuPos(prev => ({ ...prev, visible: false }));
      }
    }, 200);
  }, []);

  const handleContextMenu = useCallback((e: Event) => {
    e.preventDefault();
    const event = e as MouseEvent;
    
    const term = termRef.current;
    const ws = wsRef.current;
    const isConnected = ws?.readyState === WebSocket.OPEN;
    const hasSelection = term?.getSelection()?.length || 0;

    const items: MenuItem[] = [
      {
        label: 'Copy',
        shortcut: 'Ctrl+Shift+C',
        action: () => {
          const sel = term?.getSelection();
          if (sel) {
            navigator.clipboard.writeText(sel);
            term?.clearSelection();
          }
        },
        disabled: !hasSelection,
      },
      {
        label: 'Paste',
        shortcut: 'Ctrl+Shift+V',
        action: async () => {
          try {
            const text = await navigator.clipboard.readText();
            term?.paste(text);
            term?.focus();
          } catch {
            term?.writeln('\r\n\x1b[33mPaste failed: clipboard access denied\x1b[0m');
          }
        },
        disabled: !isConnected,
      },
      {
        label: 'Clear',
        action: () => {
          term?.write('\x1b[2J\x1b[H');
        },
      },
      {
        label: 'Reset Terminal',
        danger: true,
        action: () => {
          term?.write('\x1bc');
        },
      },
    ];

    setMenuItems(items);
    setMenuPos({ visible: true, x: event.clientX, y: event.clientY });
  }, []);

  useEffect(() => {
    if (!ref.current) return;

    // No convertEol: the shell runs on a pty, which already sends CR LF. With
    // it on, a bare LF from a full-screen program (vim, less, top) became
    // CR LF and every such screen was drawn in the wrong columns.
    const term = new XTerm({
      cursorBlink: true,
      fontSize: 13,
      fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace',
      theme: { background: '#0b0f1a', foreground: '#e2e8f0', cursor: '#818cf8' },
    });
    
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(ref.current);

    // Writing help must never touch terminal input (owner prose-only rule).
    ref.current.setAttribute('data-no-writing-help', 'true');
    const xtermTextarea = ref.current.querySelector('textarea');
    if (xtermTextarea) {
      xtermTextarea.setAttribute('data-no-writing-help', 'true');
      xtermTextarea.setAttribute('autocorrect', 'off');
      xtermTextarea.setAttribute('autocapitalize', 'off');
      xtermTextarea.setAttribute('spellcheck', 'false');
    }

    // Grab keyboard focus so keystrokes reach the terminal immediately.
    // Without this, freshly-mounted/opened terminals swallow keys until
    // the user clicks inside them.
    const focusTerminal = () => {
      try {
        term.focus();
      } catch {
        /* not attached yet */
      }
    };

    term.attachCustomKeyEventHandler((event) => {
      const copy = event.ctrlKey && event.shiftKey && event.key.toLowerCase() === 'c' && term.hasSelection();
      if (copy && event.type === 'keydown') {
        event.preventDefault();
        void navigator.clipboard?.writeText(term.getSelection());
      }
      return !copy;
    });
    const stopListening = writesWords() ? listenToPhoneKeyboard(ref.current, (keys) => term.input(keys)) : () => undefined;

    // Attach context menu handler to terminal element
    term.element!.addEventListener('contextmenu', handleContextMenu);

    const fitTerminal = () => {
      try {
        fit.fit();
        const dims = fit.proposeDimensions();
        if (dims && wsRef.current?.readyState === WebSocket.OPEN) {
          wsRef.current.send(JSON.stringify({
            type: 'resize',
            width: dims.cols,
            height: dims.rows
          }));
        }
      } catch {
        /* layout not ready */
      }
    };

    // Initial fit after DOM paint
    requestAnimationFrame(() => {
      fitTerminal();
      focusTerminal();
    });
    termRef.current = term;
    focusTerminal();

    // The server's origin, not the page's: inside the Android app the page is
    // served from localhost and a socket opened there reached nothing.
    const token = storageGetSync('jarvis_api_key') || '';
    let wsUrl: string;
    try {
      wsUrl = gatewaySocketUrl(`/api/workspaces/${encodeURIComponent(workspace.id)}/terminal`, token);
    } catch (err) {
      term.writeln(`\x1b[31m${err instanceof Error ? err.message : 'No server is configured.'}\x1b[0m`);
      return () => {
        stopListening();
        term.element?.removeEventListener('contextmenu', handleContextMenu);
        term.dispose();
      };
    }

    term.writeln('\x1b[90mConnecting to workspace sandbox interactive terminal...\x1b[0m');

    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;

    ws.onopen = () => {
      setEnded(false);
      term.writeln('\x1b[32mInteractive terminal session established.\x1b[0m\r\n');
      fitTerminal();
      focusTerminal();
    };

    ws.onmessage = async (event) => {
      let data = event.data;
      if (data instanceof Blob) {
        data = await data.text();
      }
      try {
        const msg = JSON.parse(data);
        if (msg.type === 'stdout') {
          term.write(msg.data);
        }
      } catch {
        // Raw text message
        term.write(data);
      }
    };

    ws.onerror = () => {
      term.writeln('\r\n\x1b[31mTerminal WebSocket error occurred.\x1b[0m');
    };

    ws.onclose = (event) => {
      setEnded(true);
      term.writeln(`\r\n\x1b[31mTerminal session closed (code: ${event.code}, reason: ${event.reason || 'none'}).\x1b[0m`);
    };

    // A keystroke typed while the socket is not open used to vanish with no
    // trace, which is indistinguishable from a terminal that is broken. Say it
    // once: every later keystroke would fail the same way, and repeating the
    // line would scroll the reason off the screen.
    let warnedAboutClosedSocket = false;

    term.onData((data) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(ctrlRef.current ? withCtrl(data) : data);
        if (ctrlRef.current) holdCtrl(false);
        return;
      }
      if (!warnedAboutClosedSocket) {
        warnedAboutClosedSocket = true;
        term.writeln(
          '\r\n\x1b[33mNot connected to the workspace shell, so this keystroke was not sent. Press Reconnect for a new one.\x1b[0m'
        );
      }
    });

    const onResize = () => fitTerminal();

    window.addEventListener('resize', onResize);
    const ro = new ResizeObserver(onResize);
    if (ref.current) ro.observe(ref.current);

    return () => {
      stopListening();
      term.element!.removeEventListener('contextmenu', handleContextMenu);
      window.removeEventListener('resize', onResize);
      ro.disconnect();
      // Detach first: a message or close event arriving after unmount wrote to
      // the disposed terminal.
      ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null;
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
        ws.close();
      }
      term.dispose();
    };
  }, [workspace.id, handleContextMenu, holdCtrl, session]);

  // Clicking anywhere in the pane puts the caret back in the terminal. xterm
  // only focuses when its own screen is clicked, so a click on the panel's
  // padding -- or anywhere else in the IDE followed by a click back here --
  // left the hidden textarea unfocused and every keystroke went nowhere.
  const focusOnMouseDown = useCallback(() => {
    try {
      termRef.current?.focus();
    } catch {
      /* not attached yet */
    }
  }, []);

  return (
    <div className="flex h-full w-full flex-col bg-[#0b0f1a]">
      <div className="min-h-0 flex-1 p-1" ref={ref} onMouseDown={focusOnMouseDown} data-no-writing-help="true" autoCorrect="off" autoCapitalize="off" spellCheck={false} />
      {ended && (
        <button
          type="button"
          onClick={() => {
            setEnded(false);
            setSession((count) => count + 1);
          }}
          className="m-2 min-h-11 shrink-0 rounded-xl bg-indigo-600 px-4 text-sm font-semibold text-white hover:bg-indigo-500"
        >
          Reconnect
        </button>
      )}
      <div
        role="toolbar"
        aria-label="More keys"
        className="hidden shrink-0 gap-1 overflow-x-auto border-t border-white/10 p-1 pointer-coarse:flex"
        // The keyboard stays open while these are pressed.
        onPointerDown={(event) => event.preventDefault()}
        onMouseDown={(event) => event.preventDefault()}
      >
        <button type="button" aria-pressed={ctrl} onClick={() => holdCtrl(!ctrl)} className={`h-11 min-w-12 shrink-0 rounded-lg px-3 font-mono text-sm ${ctrl ? 'bg-indigo-600 text-white' : 'bg-white/5 text-slate-200'}`}>Ctrl</button>
        {EXTRA_KEYS.map((key) => (
          <button
            key={key.name}
            type="button"
            aria-label={key.name}
            onClick={() => {
              const term = termRef.current;
              term?.input(key.app && term.modes.applicationCursorKeysMode ? key.app : key.keys);
            }}
            className="h-11 min-w-11 shrink-0 rounded-lg bg-white/5 px-3 font-mono text-sm text-slate-200 active:bg-white/20"
          >
            {key.label}
          </button>
        ))}
      </div>
      {/* Context Menu Overlay */}
      {menuPos.visible && (
        <div
          ref={menuRef}
          className="fixed z-50 min-w-[160px] bg-[#1e293b] border border-[#334155] rounded shadow-lg py-1"
          style={{ left: menuPos.x, top: menuPos.y }}
          onClick={(e) => e.stopPropagation()}
          onMouseEnter={() => { menuLeaveRef.current = false; }}
          onMouseLeave={handleMenuMouseLeave}
        >
          {menuItems.map((item, idx) => (
            <button
              key={idx}
              className={`
                w-full text-left px-4 py-2 text-sm transition-colors
                ${item.disabled ? 'opacity-40 cursor-not-allowed' : 'hover:bg-[#334155] cursor-pointer'}
                ${item.danger ? 'text-red-400' : 'text-slate-200'}
              `}
              onClick={() => {
                item.action();
                setMenuPos(prev => ({ ...prev, visible: false }));
              }}
              disabled={item.disabled}
            >
              <div className="flex items-center justify-between">
                <span>{item.label}</span>
                {item.shortcut && (
                  <span className="text-[#94a3b8] text-xs ml-4">{item.shortcut}</span>
                )}
              </div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
