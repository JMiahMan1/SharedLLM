import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import { AlertCircle, Shield } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { api } from '../services/api';
import { redirectBrowser } from '../lib/browserRedirect';

/**
 * Where Jarvis sends a browser to sign in to an OAuth2/OIDC client - the
 * unified login (docs/UNIFIED_LOGIN.md): HomeHub's /auth/authorize, Music
 * Assistant's "sign in with Home Assistant" button, MailCow's generic OIDC
 * client, and any other client registered in Identity.
 *
 * Not signed in? Go to /login carrying the whole request in `next`, so the
 * client's flow resumes right after the password. Signed in? Trade this
 * browser's session for a short-lived, single-use authorization code and
 * follow the client's redirect with it. Public clients use PKCE S256;
 * confidential OIDC clients may omit PKCE (the server decides whether it is
 * required), and OIDC parameters (response_type, scope, nonce) ride through
 * unchanged. The API key itself never leaves this page: the client receives
 * only the code, and no secret is ever placed in the redirect.
 */
const OAuthAuthorize = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const { token, isLoading } = useAuth();
  const [error, setError] = useState('');
  const started = useRef(false);
  const params = new URLSearchParams(location.search);
  const clientId = params.get('client_id') ?? '';
  const redirectUri = params.get('redirect_uri') ?? '';
  const state = params.get('state') ?? '';
  const challenge = params.get('code_challenge') ?? '';
  const method = params.get('code_challenge_method') ?? 'S256';
  const responseType = params.get('response_type') ?? '';
  const scope = params.get('scope') ?? '';
  const nonce = params.get('nonce') ?? '';
  // Derived, not state: a malformed request is a property of the URL, and
  // computing it here keeps the effect free of synchronous setState. PKCE is
  // optional in the URL because confidential clients may authenticate with a
  // secret; Identity enforces it for public clients and rejects a non-S256
  // method. State is always required and echoed back unchanged.
  const paramsError =
    !clientId || !redirectUri || !state
      ? 'This sign-in request is missing required parameters (client_id, redirect_uri, state).'
      : responseType && responseType !== 'code'
        ? 'This sign-in request must use response_type=code.'
        : method !== 'S256'
          ? 'This sign-in request must use PKCE code_challenge_method S256.'
          : '';

  useEffect(() => {
    if (started.current || isLoading || paramsError) return;
    if (!token) {
      // The whole request rides along in `next`: after the password, Login
      // comes back here and the client's flow continues where it left off.
      started.current = true;
      navigate(`/login?next=${encodeURIComponent(location.pathname + location.search)}`, { replace: true });
      return;
    }
    started.current = true;
    void (async () => {
      try {
        const data = await api.oauthAuthorize({
          client_id: clientId,
          redirect_uri: redirectUri,
          state,
          code_challenge_method: method,
          ...(challenge ? { code_challenge: challenge } : {}),
          ...(responseType ? { response_type: responseType } : {}),
          ...(scope ? { scope } : {}),
          ...(nonce ? { nonce } : {}),
        });
        // Follow only the redirect the server validated and returned. The
        // query's redirect_uri was sent for validation, but falling back to
        // it here would turn this page into an open redirect for any answer
        // that omits the field - so a missing, malformed, or non-http(s)
        // answer is an error shown to the person, never a navigation.
        const target = typeof data.redirect_uri === 'string' ? data.redirect_uri : '';
        if (!target) {
          setError('Jarvis did not say where to send you back to. Close it and try again.');
          return;
        }
        let url: URL;
        try {
          url = new URL(target);
        } catch {
          setError('Jarvis returned a redirect address this browser cannot use. Close it and try again.');
          return;
        }
        if (url.protocol !== 'http:' && url.protocol !== 'https:') {
          setError('Jarvis returned a redirect this browser will not follow. Close it and try again.');
          return;
        }
        url.searchParams.set('code', data.code);
        url.searchParams.set('state', data.state || state);
        redirectBrowser(url.toString());
      } catch (err: unknown) {
        const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
        setError(
          typeof detail === 'string' && detail
            ? detail
            : 'Jarvis could not complete the sign-in for this app. Close it and try again.',
        );
      }
    })();
  }, [token, isLoading, paramsError, location, navigate, clientId, redirectUri, state, challenge, method, responseType, scope, nonce]);

  return (
    <div className="min-h-dvh flex items-center justify-center p-4 bg-slate-950" data-testid="oauth-authorize">
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        className="glass-panel w-full max-w-md p-6 sm:p-10"
      >
        <div className="flex flex-col items-center text-center">
          <div className="p-4 rounded-2xl bg-purple-600/20 text-purple-400 mb-4 border border-purple-500/20">
            <Shield size={32} />
          </div>
          <h1 className="text-2xl font-bold text-white tracking-tight">Sign in to continue</h1>
          {error || paramsError ? (
            <p
              role="alert"
              data-testid="oauth-authorize-error"
              className="mt-4 p-3 rounded-lg bg-red-500/10 border border-red-500/20 text-red-400 text-sm flex items-center gap-2"
            >
              <AlertCircle size={16} className="shrink-0" /> {error || paramsError}
            </p>
          ) : (
            <p data-testid="oauth-authorize-working" className="mt-4 text-slate-400 text-sm">
              {token ? 'Signing you in...' : 'Taking you to the Jarvis sign-in...'}
            </p>
          )}
        </div>
      </motion.div>
    </div>
  );
};

export default OAuthAuthorize;
