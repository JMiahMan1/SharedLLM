import { useState, useEffect } from 'react';
import { motion } from 'framer-motion';
import { Shield, Lock, User, AlertCircle, Server, WifiOff, Wifi, Eye, EyeOff } from 'lucide-react';
import { Capacitor } from '@capacitor/core';
import { useAuth } from '../context/AuthContext';
import { useHaptics } from '../hooks/useHaptics';
import { useLocation, useNavigate } from 'react-router-dom';
import { storageGet, storageSet } from '../lib/storage';
import { checkConnectivity, normalizeServerUrl } from '../lib/connectivity';
import { DEFAULT_SERVER_URL } from '../lib/serverUrl';
import { readSignOutMessage } from '../lib/signOutNotice';
import { inAppPath } from '../lib/noticeLink';

const Login = () => {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [serverUrl, setServerUrl] = useState('');
  const [error, setError] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [connectivity, setConnectivity] = useState<{ ok: boolean; latency?: number; error?: string } | null>(null);
  const { login, initError } = useAuth();
  const { trigger } = useHaptics();
  const navigate = useNavigate();
  const location = useLocation();
  const showServerField = Capacitor.isNativePlatform();
  // Why this device was signed out (a reset sign-in, a refused key). It stays
  // until the next successful sign-in, so a reload does not lose it.
  const [signOutNotice] = useState(() => readSignOutMessage());
  const notices = [signOutNotice, initError].filter((m, i, all): m is string => Boolean(m) && all.indexOf(m) === i);

  useEffect(() => {
    const loadSaved = async () => {
      const saved = await storageGet('jarvis_last_username');
      if (saved) setUsername(saved);
      if (Capacitor.isNativePlatform()) {
        const savedServer = await storageGet('jarvis_server_url');
        const activeServer = savedServer || DEFAULT_SERVER_URL;
        setServerUrl(activeServer);
        // A build without VITE_DEFAULT_SERVER_URL has no address: say so, never guess one.
        if (!activeServer) {
          setConnectivity({ ok: false, error: 'No server configured. Enter your Jarvis server URL.' });
          return;
        }
        const result = await checkConnectivity(activeServer);
        setConnectivity(result);
      }
    };
    loadSaved();
  }, []);

  const handleTestConnection = async () => {
    if (!serverUrl) return;
    const url = normalizeServerUrl(serverUrl);
    setConnectivity({ ok: false, error: 'Testing...' });
    const result = await checkConnectivity(url);
    setConnectivity(result);
    trigger('light');
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setIsLoading(true);
    try {
      if (showServerField && serverUrl) {
        await storageSet('jarvis_server_url', normalizeServerUrl(serverUrl));
      }
      await login({ username, password });
      await storageSet('jarvis_last_username', username);
      // Back to the page that asked for a sign-in (a tapped notification, a
      // bookmark, an OAuth2 client's /oauth/authorize carrying its whole
      // request in `next`), never a login loop.
      const queryNext = inAppPath(new URLSearchParams(location.search).get('next') || '');
      const stateFrom = inAppPath((location.state as { from?: unknown } | null)?.from);
      let savedBeloved = '';
      try {
        if (!queryNext && !stateFrom) {
          savedBeloved = inAppPath(window.sessionStorage.getItem('jarvis_beloved_return_path') || '') || '';
        }
        window.sessionStorage.removeItem('jarvis_beloved_return_path');
      } catch {
        // Private window: no saved return path.
      }
      const from = queryNext || stateFrom || (savedBeloved.startsWith('/beloved') ? savedBeloved : '');
      navigate(from && !from.startsWith('/login') ? from : '/', { replace: true });
    } catch (err: unknown) {
      if (err instanceof Error) {
        const axiosError = err as import('axios').AxiosError & { response?: { data?: { detail?: string } } };
        setError(
          axiosError.response?.data?.detail || 
          err.message || 
          'Authentication failed'
        );
      } else {
        setError('Authentication failed');
      }
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-dvh flex items-center justify-center p-4 sm:p-6 safe-area-top safe-area-bottom bg-slate-950">
      <div className="absolute inset-0 overflow-hidden pointer-events-none">
        <div className="absolute top-1/4 left-1/4 w-96 h-96 bg-purple-600/20 rounded-full blur-[128px]" />
        <div className="absolute bottom-1/4 right-1/4 w-96 h-96 bg-blue-600/20 rounded-full blur-[128px]" />
      </div>

      <motion.div 
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        className="glass-panel w-full max-w-md p-6 sm:p-10 relative z-10"
      >
        <div className="flex flex-col items-center mb-8">
          <div className="p-4 rounded-2xl bg-purple-600/20 text-purple-400 mb-4 border border-purple-500/20">
            <Shield size={32} />
          </div>
          <h1 className="text-3xl font-bold text-white tracking-tight">Jarvis OS</h1>
          <p className="text-slate-400 mt-2">Family AI Home Operating System</p>
        </div>

        {notices.map((notice) => (
          <motion.div
            key={notice}
            role="status"
            data-testid="login-notice"
            initial={{ opacity: 0, x: -10 }}
            animate={{ opacity: 1, x: 0 }}
            className="p-3 rounded-lg bg-red-500/10 border border-red-500/20 text-red-400 text-sm flex items-center gap-2 mb-6"
          >
            <AlertCircle size={16} className="shrink-0" /> {notice}
          </motion.div>
        ))}

          <form onSubmit={handleSubmit} className="space-y-6">
            {showServerField && (
              <div>
                <label htmlFor="login-server" className="block text-sm font-medium text-slate-300 mb-2">Server URL</label>
                <div className="flex gap-2">
                  <div className="relative flex-1">
                    <Server className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" size={18} />
                    <input 
                      id="login-server"
                      type="url"
                      value={serverUrl}
                      onChange={(e) => setServerUrl(e.target.value)}
                      className="glass-input w-full pl-10"
                      placeholder="https://your-jarvis-server.com"
                      autoCapitalize="none"
                      autoCorrect="off"
                      inputMode="url"
                      required
                    />
                  </div>
                  <button
                    type="button"
                    onClick={handleTestConnection}
                    className="glass-button px-3 min-w-[48px] min-h-11"
                    title="Test connection"
                    aria-label="Test connection"
                  >
                    {connectivity?.ok ? (
                      <Wifi size={18} className="text-green-400" />
                    ) : connectivity?.error === 'Testing...' ? (
                      <div className="w-4 h-4 border-2 border-slate-400 border-t-transparent rounded-full animate-spin" />
                    ) : (
                      <WifiOff size={18} className="text-red-400" />
                    )}
                  </button>
                </div>
                {connectivity && connectivity.error && connectivity.error !== 'Testing...' && (
                  <p className="text-xs text-red-400 mt-1">{connectivity.error}</p>
                )}
                {connectivity?.ok && (
                  <p className="text-xs text-green-400 mt-1">Connected ({connectivity.latency}ms)</p>
                )}
              </div>
            )}

            <div>
              <label htmlFor="login-username" className="block text-sm font-medium text-slate-300 mb-2">Username</label>
              <div className="relative">
                <User className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" size={18} />
                <input 
                  id="login-username"
                  type="text"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  className="glass-input w-full pl-10"
                  placeholder="Enter username"
                  autoComplete="username"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  required
                />
              </div>
            </div>

            <div>
              <label htmlFor="login-password" className="block text-sm font-medium text-slate-300 mb-2">Password</label>
              <div className="relative">
                <Lock className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" size={18} />
                <input 
                  id="login-password"
                  type={showPassword ? 'text' : 'password'} // password-toggle: its own eye below, beside the lock icon
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="glass-input w-full pl-10 pr-12"
                  placeholder="Enter password"
                  autoComplete="current-password"
                  required
                  aria-describedby={error ? 'login-error' : undefined}
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  aria-pressed={showPassword}
                  className="absolute right-1 top-1/2 -translate-y-1/2 flex h-10 w-10 pointer-coarse:h-11 pointer-coarse:w-11 items-center justify-center rounded-lg text-slate-400 hover:text-white transition-colors"
                >
                  {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
                </button>
              </div>
            </div>

            {error && (
              <motion.div 
                id="login-error"
                role="alert"
                initial={{ opacity: 0, x: -10 }}
                animate={{ opacity: 1, x: 0 }}
                className="p-3 rounded-lg bg-red-500/10 border border-red-500/20 text-red-400 text-sm flex items-center gap-2"
              >
                <AlertCircle size={16} /> {error}
              </motion.div>
            )}

            <button 
              type="submit"
              disabled={isLoading}
              className="glass-button w-full py-3 bg-purple-600 hover:bg-purple-500 text-white font-semibold shadow-lg shadow-purple-900/20 disabled:opacity-50"
            >
              {isLoading ? 'Authenticating...' : 'Sign In'}
            </button>
          </form>
      </motion.div>
    </div>
  );
};

export default Login;
