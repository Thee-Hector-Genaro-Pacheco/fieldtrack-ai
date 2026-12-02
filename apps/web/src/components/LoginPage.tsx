import React, { useEffect, useRef, useState } from 'react';
import { Lock, LogIn, Shield, WifiOff } from 'lucide-react';
import { LoginError, login, type AuthSession } from '../lib/api';

interface LoginPageProps {
  checking: boolean;
  unreachable: boolean;
  onRetry: () => void;
  onLoggedIn: (session: AuthSession) => void;
}

export const LoginPage: React.FC<LoginPageProps> = ({ checking, unreachable, onRetry, onLoggedIn }) => {
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lockedUntil, setLockedUntil] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const inputRef = useRef<HTMLInputElement>(null);

  // Count down a rate-limit lockout
  useEffect(() => {
    if (!lockedUntil) return;
    const t = setInterval(() => {
      const n = Date.now();
      setNow(n);
      if (n >= lockedUntil) {
        setLockedUntil(null);
        setError(null);
      }
    }, 1000);
    return () => clearInterval(t);
  }, [lockedUntil]);

  const secondsLeft = lockedUntil ? Math.max(0, Math.ceil((lockedUntil - now) / 1000)) : 0;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password || busy || secondsLeft) return;
    setBusy(true);
    setError(null);
    try {
      const session = await login(password);
      setPassword('');
      onLoggedIn(session);
    } catch (err) {
      if (err instanceof LoginError && err.status === 429 && err.retryAfter) {
        setLockedUntil(Date.now() + err.retryAfter * 1000);
        setNow(Date.now());
        setError('Too many failed attempts.');
      } else {
        setError(err instanceof Error ? err.message : 'Login failed');
      }
      setPassword('');
      inputRef.current?.focus();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-screen">
      <form className="login-card panel-container" onSubmit={submit}>
        <div className="login-brand">
          <Shield size={36} className="header-logo" />
          <div>
            <h1 className="header-title">FIELDTRACK AI</h1>
            <p className="header-subtitle">Home console</p>
          </div>
        </div>

        {unreachable ? (
          <div className="login-unreachable">
            <WifiOff size={22} />
            <p>Can't reach the Pi agent. Check that you're on the home network or connected to Tailscale.</p>
            <button type="button" className="login-button" onClick={onRetry}>
              Try again
            </button>
          </div>
        ) : (
          <>
            <label className="login-field">
              <span className="led-field-label font-mono">
                <Lock size={12} /> PASSWORD
              </span>
              <input
                ref={inputRef}
                type="password"
                name="password"
                autoComplete="current-password"
                autoFocus
                className="login-input font-mono"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={checking || busy}
                aria-invalid={!!error}
              />
            </label>
            <button type="submit" className="login-button" disabled={checking || busy || !password || secondsLeft > 0}>
              <LogIn size={18} />
              {checking ? 'Checking session…' : busy ? 'Signing in…' : secondsLeft ? `Locked: ${secondsLeft}s` : 'Sign in'}
            </button>
            {error && (
              <div className="home-error font-mono" role="alert">
                {error}
                {secondsLeft > 0 && ` Try again in ${secondsLeft}s.`}
              </div>
            )}
          </>
        )}
      </form>
    </div>
  );
};
