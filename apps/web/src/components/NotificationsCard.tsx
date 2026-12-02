import React, { useEffect, useState } from 'react';
import { Bell, BellOff, Send } from 'lucide-react';
import { fetchNotificationStatus, saveNotificationSettings, sendTestNotification } from '../lib/api';
import { usePolling } from '../hooks/usePolling';
import type { NotificationSettings } from '../types/home';

const formatDateTime = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : 'Never';

export const NotificationsCard: React.FC = () => {
  const { data: status, error, setData } = usePolling(fetchNotificationStatus, 10000);
  const [draft, setDraft] = useState<NotificationSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  // Start editing from the agent's settings; don't clobber edits on later polls
  useEffect(() => {
    if (status && draft === null) setDraft(status.settings);
  }, [status, draft]);

  const configured = (status?.configured_providers.length ?? 0) > 0;
  const armed = status?.settings.armed ?? false;
  const dirty =
    !!status &&
    !!draft &&
    (draft.cooldown_seconds !== status.settings.cooldown_seconds ||
      (draft.quiet_start || null) !== status.settings.quiet_start ||
      (draft.quiet_end || null) !== status.settings.quiet_end);

  const save = async (next: NotificationSettings, note: string) => {
    setBusy(true);
    setMessage(null);
    try {
      const result = await saveNotificationSettings({
        ...next,
        quiet_start: next.quiet_start || null,
        quiet_end: next.quiet_end || null,
      });
      setData(result);
      setDraft(result.settings);
      setMessage({ ok: true, text: note });
    } catch (err) {
      setMessage({ ok: false, text: err instanceof Error ? err.message : 'Failed to save settings' });
    } finally {
      setBusy(false);
    }
  };

  const toggleArmed = () => {
    if (!status) return;
    save({ ...status.settings, armed: !armed }, armed ? 'Alerts disarmed' : 'Alerts armed');
  };

  const test = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const r = await sendTestNotification();
      setMessage({ ok: true, text: `Test sent via ${r.providers.join(', ')}` });
    } catch (err) {
      setMessage({ ok: false, text: err instanceof Error ? err.message : 'Test notification failed' });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="panel-container home-card notifications-card">
      <div className="panel-header home-card-header">
        <div className="home-title-group">
          {armed ? <Bell size={20} className="panel-icon cyan-glow" /> : <BellOff size={20} className="panel-icon orange-glow" />}
          <h2 className="panel-title">Notifications</h2>
        </div>
        <div className="home-header-badges">
          {status?.in_quiet_hours && <span className="home-badge">QUIET HOURS</span>}
          {status && !configured && <span className="home-badge home-badge-stale">NOT CONFIGURED</span>}
        </div>
      </div>

      <button
        className={`arm-switch${armed ? ' is-armed' : ''}`}
        role="switch"
        aria-checked={armed}
        onClick={toggleArmed}
        disabled={busy || !status}
      >
        <span className="arm-switch-track">
          <span className="arm-switch-thumb" />
        </span>
        <span className="arm-switch-label">
          {armed ? 'Armed: motion sends an alert' : 'Disarmed: no motion alerts'}
        </span>
      </button>

      {draft && (
        <form
          className="notify-form"
          onSubmit={(e) => {
            e.preventDefault();
            if (draft) save(draft, 'Settings saved');
          }}
        >
          <label className="lcd-field">
            <span className="led-field-label font-mono">COOLDOWN BETWEEN ALERTS (MIN)</span>
            <input
              type="number"
              min={0}
              max={1440}
              className="lcd-input font-mono"
              value={Math.round(draft.cooldown_seconds / 60)}
              onChange={(e) => setDraft({ ...draft, cooldown_seconds: Math.max(0, Number(e.target.value) || 0) * 60 })}
            />
          </label>
          <div className="notify-quiet">
            <label className="lcd-field">
              <span className="led-field-label font-mono">QUIET FROM</span>
              <input
                type="time"
                className="lcd-input font-mono"
                value={draft.quiet_start ?? ''}
                onChange={(e) => setDraft({ ...draft, quiet_start: e.target.value || null })}
              />
            </label>
            <label className="lcd-field">
              <span className="led-field-label font-mono">UNTIL</span>
              <input
                type="time"
                className="lcd-input font-mono"
                value={draft.quiet_end ?? ''}
                onChange={(e) => setDraft({ ...draft, quiet_end: e.target.value || null })}
              />
            </label>
          </div>
          <div className="lcd-actions">
            <button type="submit" className="led-preset-btn" disabled={busy || !dirty}>
              Save
            </button>
            <button type="button" className="led-preset-btn" disabled={busy || !configured} onClick={test}>
              <Send size={14} /> Send test notification
            </button>
          </div>
        </form>
      )}

      <div className="home-footer font-mono">
        <span>Last alert: {formatDateTime(status?.last_alert_at ?? null)}</span>
        <span className="home-footer-right">
          {configured ? `via ${status?.configured_providers.join(', ')}` : 'Set NTFY_TOPIC in the agent .env'}
        </span>
      </div>
      {message && <div className={`home-error font-mono${message.ok ? ' is-ok' : ''}`}>{message.text}</div>}
      {!message && status?.last_error && <div className="home-error font-mono">Last delivery failed: {status.last_error}</div>}
      {error && <div className="home-error font-mono">{error}</div>}
    </div>
  );
};
