import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Lightbulb, AlertTriangle, Power } from 'lucide-react';
import { fetchRgbStatus, setRgbColor, turnRgbOff } from '../lib/api';
import type { RGBStatusResponse } from '../types/rgb';

const MAX_BRIGHTNESS = 0.2;
const DEBOUNCE_MS = 100;

const PRESETS: { label: string; hex: string }[] = [
  { label: 'White', hex: '#ffffff' },
  { label: 'Red', hex: '#ff0000' },
  { label: 'Green', hex: '#00ff00' },
  { label: 'Blue', hex: '#0000ff' },
];

const hexToRgb = (hex: string) => ({
  r: parseInt(hex.slice(1, 3), 16),
  g: parseInt(hex.slice(3, 5), 16),
  b: parseInt(hex.slice(5, 7), 16),
});

const rgbToHex = (r: number, g: number, b: number) =>
  `#${[r, g, b].map((v) => v.toString(16).padStart(2, '0')).join('')}`;

export const LedColorPanel: React.FC = () => {
  const [hex, setHex] = useState<string>('#ffffff');
  const [brightness, setBrightness] = useState<number>(MAX_BRIGHTNESS);
  const [isOff, setIsOff] = useState<boolean>(true);
  const [status, setStatus] = useState<RGBStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const debounceTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // Only the most recent request may update status/error, so a slow
  // earlier response can't overwrite a newer one.
  const requestSeq = useRef(0);

  const run = useCallback(async (request: () => Promise<RGBStatusResponse>) => {
    const seq = ++requestSeq.current;
    try {
      const data = await request();
      if (seq === requestSeq.current) {
        setStatus(data);
        setError(null);
      }
    } catch (err) {
      if (seq === requestSeq.current) {
        setError(err instanceof Error ? err.message : 'Failed to update LED color');
      }
    }
  }, []);

  const sendColor = useCallback(
    (nextHex: string, nextBrightness: number, immediate = false) => {
      if (debounceTimer.current) clearTimeout(debounceTimer.current);
      const send = () => run(() => setRgbColor({ ...hexToRgb(nextHex), brightness: nextBrightness }));
      if (immediate) {
        send();
      } else {
        debounceTimer.current = setTimeout(send, DEBOUNCE_MS);
      }
    },
    [run],
  );

  useEffect(() => {
    let active = true;
    fetchRgbStatus()
      .then((data) => {
        if (!active) return;
        setStatus(data);
        if (data.current_state === 'color' && data.color) {
          setHex(rgbToHex(...data.color));
          setBrightness(Math.min(MAX_BRIGHTNESS, data.brightness));
          setIsOff(false);
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Pi agent unreachable');
      });
    return () => {
      active = false;
      if (debounceTimer.current) clearTimeout(debounceTimer.current);
    };
  }, []);

  const handleColorChange = (nextHex: string) => {
    setHex(nextHex);
    setIsOff(false);
    sendColor(nextHex, brightness);
  };

  const handleBrightnessChange = (nextBrightness: number) => {
    setBrightness(nextBrightness);
    setIsOff(false);
    sendColor(hex, nextBrightness);
  };

  const handlePreset = (presetHex: string) => {
    setHex(presetHex);
    setIsOff(false);
    sendColor(presetHex, brightness, true);
  };

  const handleOff = () => {
    if (debounceTimer.current) clearTimeout(debounceTimer.current);
    setIsOff(true);
    run(turnRgbOff);
  };

  // Map 0..0.2 onto a visible range so the swatch isn't nearly black at the cap
  const glow = isOff ? 0 : 0.25 + (brightness / MAX_BRIGHTNESS) * 0.75;

  return (
    <div className="panel-container led-panel-container">
      <div className="panel-header led-panel-header">
        <div className="led-title-group">
          <Lightbulb size={20} className="panel-icon cyan-glow" />
          <h2 className="panel-title">LED Color</h2>
        </div>
        {status && (
          <span className="led-driver-badge font-mono">
            {status.driver.toUpperCase()} · GPIO{status.gpio_pin} · {status.pixel_count} PX
          </span>
        )}
      </div>

      <div className="led-body">
        <div
          className="led-swatch"
          style={{
            backgroundColor: isOff ? 'var(--bg-primary)' : hex,
            opacity: isOff ? 1 : glow,
            boxShadow: isOff ? 'none' : `0 0 ${Math.round(glow * 28)}px ${hex}`,
          }}
          aria-label={isOff ? 'LEDs off' : `Current LED color ${hex}`}
          role="img"
        />

        <div className="led-controls">
          <label className="led-field">
            <span className="led-field-label font-mono">COLOR</span>
            <div className="led-color-row">
              <input
                type="color"
                value={hex}
                onChange={(e) => handleColorChange(e.target.value)}
                className="led-color-input"
                aria-label="LED color"
              />
              <span className="font-mono led-hex">{hex.toUpperCase()}</span>
            </div>
          </label>

          <label className="led-field">
            <span className="led-field-label font-mono">
              BRIGHTNESS {Math.round((brightness / MAX_BRIGHTNESS) * 100)}% ({brightness.toFixed(2)})
            </span>
            <input
              type="range"
              min={0}
              max={MAX_BRIGHTNESS}
              step={0.01}
              value={brightness}
              onChange={(e) => handleBrightnessChange(Number(e.target.value))}
              className="led-brightness-input"
              aria-label="LED brightness"
            />
          </label>
        </div>
      </div>

      <div className="led-presets">
        {PRESETS.map((p) => (
          <button
            key={p.label}
            onClick={() => handlePreset(p.hex)}
            className="led-preset-btn"
            aria-label={`Set LEDs to ${p.label.toLowerCase()}`}
          >
            <span className="led-preset-dot" style={{ backgroundColor: p.hex }} />
            <span>{p.label}</span>
          </button>
        ))}
        <button onClick={handleOff} className="led-preset-btn led-off-btn" aria-label="Turn LEDs off">
          <Power size={14} />
          <span>Off</span>
        </button>
      </div>

      {error && (
        <div className="motion-toast toast-error led-error">
          <AlertTriangle size={16} />
          <span>{error}</span>
        </div>
      )}
    </div>
  );
};
