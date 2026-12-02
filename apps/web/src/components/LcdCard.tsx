import React, { useState } from 'react';
import { Monitor, Send, RotateCcw } from 'lucide-react';
import { clearLcdMessage, fetchLcdStatus, sendLcdMessage } from '../lib/api';
import { usePolling } from '../hooks/usePolling';

const WIDTH = 16;
// What the HD44780 can show: printable ASCII plus the degree sign
const VALID = /^[\x20-\x7E°]*$/;

const DURATIONS = [
  { label: '10 s', value: 10 },
  { label: '30 s', value: 30 },
  { label: '1 min', value: 60 },
  { label: '5 min', value: 300 },
  { label: '15 min', value: 900 },
];

const MODE_TEXT = { rotation: 'ROTATING', message: 'CUSTOM MESSAGE', alert: 'ALERT' } as const;

const LcdRow: React.FC<{ text: string }> = ({ text }) => (
  <div className="lcd-row">
    {text
      .padEnd(WIDTH)
      .slice(0, WIDTH)
      .split('')
      .map((ch, i) => (
        <span key={i} className="lcd-cell">
          {ch === ' ' ? ' ' : ch}
        </span>
      ))}
  </div>
);

export const LcdCard: React.FC = () => {
  const { data: lcd, error, setData } = usePolling(fetchLcdStatus, 1000);
  const [line1, setLine1] = useState('');
  const [line2, setLine2] = useState('');
  const [duration, setDuration] = useState(30);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const invalid = !VALID.test(line1) || !VALID.test(line2);
  const empty = line1.trim() === '' && line2.trim() === '';

  const act = async (fn: () => ReturnType<typeof fetchLcdStatus>) => {
    setBusy(true);
    setActionError(null);
    try {
      setData(await fn());
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'LCD request failed');
    } finally {
      setBusy(false);
    }
  };

  const counter = (value: string) => (
    <span className={`lcd-counter font-mono${value.length >= WIDTH ? ' is-full' : ''}`}>
      {value.length}/{WIDTH}
    </span>
  );

  return (
    <div className="panel-container home-card lcd-card">
      <div className="panel-header home-card-header">
        <div className="home-title-group">
          <Monitor size={20} className="panel-icon cyan-glow" />
          <h2 className="panel-title">LCD Display</h2>
        </div>
        <div className="home-header-badges">
          {lcd && <span className="home-badge">{MODE_TEXT[lcd.mode]}{lcd.page ? ` · ${lcd.page.toUpperCase()}` : ''}</span>}
          {lcd?.mock_mode && <span className="home-badge home-badge-sim">MOCK</span>}
        </div>
      </div>

      <div className={`lcd-preview${lcd?.mock_mode ? ' is-mock' : ''}`} aria-label={lcd ? `LCD shows: ${lcd.line1.trim()} / ${lcd.line2.trim()}` : 'LCD preview'}>
        <LcdRow text={lcd?.line1 ?? ''} />
        <LcdRow text={lcd?.line2 ?? ''} />
      </div>
      <div className="home-footer font-mono">
        <span>
          {lcd?.hardware_present ? `I2C bus ${lcd.i2c_bus} @ ${lcd.i2c_address}` : 'No LCD on I2C: preview only'}
        </span>
        {lcd?.message_expires_at && (
          <span className="home-footer-right">Message until {new Date(lcd.message_expires_at).toLocaleTimeString()}</span>
        )}
      </div>

      <form
        className="lcd-composer"
        onSubmit={(e) => {
          e.preventDefault();
          if (!invalid && !empty) act(() => sendLcdMessage({ line1, line2, duration_seconds: duration }));
        }}
      >
        <label className="lcd-field">
          <span className="led-field-label font-mono">LINE 1 {counter(line1)}</span>
          <input
            className="lcd-input font-mono"
            value={line1}
            maxLength={WIDTH}
            onChange={(e) => setLine1(e.target.value)}
            placeholder="WELCOME HOME"
            aria-label="LCD line 1"
          />
        </label>
        <label className="lcd-field">
          <span className="led-field-label font-mono">LINE 2 {counter(line2)}</span>
          <input
            className="lcd-input font-mono"
            value={line2}
            maxLength={WIDTH}
            onChange={(e) => setLine2(e.target.value)}
            placeholder="DINNER AT 7"
            aria-label="LCD line 2"
          />
        </label>
        {invalid && <div className="home-error font-mono">Only plain ASCII characters and ° can be shown.</div>}
        <div className="lcd-actions">
          <select className="lcd-select font-mono" value={duration} onChange={(e) => setDuration(Number(e.target.value))} aria-label="Show message for">
            {DURATIONS.map((d) => (
              <option key={d.value} value={d.value}>
                Show for {d.label}
              </option>
            ))}
          </select>
          <button type="submit" className="led-preset-btn" disabled={busy || invalid || empty}>
            <Send size={14} /> Send
          </button>
          <button type="button" className="led-preset-btn" disabled={busy || lcd?.mode === 'rotation'} onClick={() => act(clearLcdMessage)}>
            <RotateCcw size={14} /> Back to rotation
          </button>
        </div>
      </form>
      {(actionError || error) && <div className="home-error font-mono">{actionError ?? error}</div>}
    </div>
  );
};
