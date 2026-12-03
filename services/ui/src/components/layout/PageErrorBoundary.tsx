import { Component, Fragment, type ErrorInfo, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { RefreshCw } from 'lucide-react';
import { HEADER_ACTION } from '../ui/PageHeader';
import { ErrorReference } from '../ui/StateViews';
import { errorReference } from '../../lib/errorRef';

/**
 * Keeps one broken screen from taking the whole app with it.
 *
 * The app has a single top-level ErrorBoundary, which replaces the shell too,
 * so a page that throws while drawing loses the navigation with it. This one
 * sits inside the shell around a page's content: the page becomes a quiet
 * "this screen could not be shown" panel with a try again, a way home, and a
 * reference to quote, and the app around it keeps working.
 */

interface Props { children: ReactNode }
interface State { error: Error | null; attempt: number }

export default class PageErrorBoundary extends Component<Props, State> {
  state: State = { error: null, attempt: 0 };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('[PageErrorBoundary]', error, info.componentStack);
  }

  /** Forget the failure and draw the page again from scratch. */
  private retry = () => this.setState((s) => ({ error: null, attempt: s.attempt + 1 }));

  render() {
    const { error, attempt } = this.state;
    if (!error) return <Fragment key={attempt}>{this.props.children}</Fragment>;
    return (
      <div className="glass-panel mx-auto max-w-xl rounded-2xl border border-white/10 p-5 sm:p-6" role="alert" data-testid="page-error">
        <div className="flex items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-red-500/20 bg-red-500/10 text-red-300" aria-hidden>
            <RefreshCw size={18} />
          </span>
          <div className="min-w-0">
            <h2 className="text-lg font-semibold text-white">This screen could not be shown</h2>
            <p className="mt-1 text-sm text-slate-300">
              Jarvis hit a problem showing this page. Try again, and if it keeps happening, copy the reference below into a report.
            </p>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <button type="button" onClick={this.retry} className={HEADER_ACTION}>
            <RefreshCw size={14} aria-hidden />Try again
          </button>
          <Link to="/" className={HEADER_ACTION}>Go home</Link>
        </div>
        <div className="mt-3">
          <ErrorReference reference={errorReference(error)} />
        </div>
      </div>
    );
  }
}