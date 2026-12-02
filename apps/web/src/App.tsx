import { useCallback, useEffect, useState } from 'react';
import { TelemetryDashboard } from './components/TelemetryDashboard';
import { LoginPage } from './components/LoginPage';
import { UNAUTHORIZED_EVENT, fetchSession, logout } from './lib/api';

type AuthState = 'checking' | 'in' | 'out' | 'unreachable';

function App() {
  const [auth, setAuth] = useState<AuthState>('checking');
  const [authDisabled, setAuthDisabled] = useState(false);

  const check = useCallback(async () => {
    try {
      const session = await fetchSession();
      setAuthDisabled(session?.auth_disabled ?? false);
      setAuth(session ? 'in' : 'out');
    } catch {
      setAuth('unreachable');
    }
  }, []);

  useEffect(() => {
    check();
  }, [check]);

  // Any API call that comes back 401 (expired or revoked session) ends the visit
  useEffect(() => {
    const onUnauthorized = () => setAuth((prev) => (prev === 'in' ? 'out' : prev));
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  const onLogout = async () => {
    await logout();
    setAuth('out');
  };

  if (auth === 'in') {
    return <TelemetryDashboard onLogout={authDisabled ? undefined : onLogout} />;
  }
  return (
    <LoginPage
      checking={auth === 'checking'}
      unreachable={auth === 'unreachable'}
      onRetry={check}
      onLoggedIn={(s) => {
        setAuthDisabled(s.auth_disabled);
        setAuth('in');
      }}
    />
  );
}

export default App;
