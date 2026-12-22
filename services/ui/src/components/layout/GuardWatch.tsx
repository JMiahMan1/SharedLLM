import { useContext, useEffect } from 'react';
import { Capacitor } from '@capacitor/core';
import { checkGuard } from '../../lib/guardWatch';
import { AuthContext } from '../../context/AuthContext';

const CHECK_MS = 5 * 60 * 1000;

export default function GuardWatch() {
  const user = useContext(AuthContext)?.user;
  const username = user?.username;
  const isExternal = user?.account_scope === 'external';
  useEffect(() => {
    if (isExternal || !username || Capacitor.getPlatform() !== 'android') return undefined;
    const tick = () => void checkGuard(username).catch(() => undefined);
    tick();
    const timer = window.setInterval(tick, CHECK_MS);
    return () => window.clearInterval(timer);
  }, [username, isExternal]);
  return null;
}
