import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Lightbulb, AlertTriangle, Power } from 'lucide-react';
import { fetchRgbStatus, setRgbColor, setRgbEffect, setRgbState, turnRgbOff } from '../lib/api';
import type { RGBAgentState } from '../lib/api';
import type { RGBEffectName, RGBStatusResponse } from '../types/rgb';

const MAX_BRIGHTNESS = 0.2;
const DEBOUNCE_MS = 100;
const MIN_SPEED = 0.1;
const MAX_SPEED = 5.0;
const DEFAULT_SPEED = 1.0;
// Boot, motion and snapshot are short overrides on the agent, so poll status
// to move the highlight back when they expire.
const STATUS_POLL_MS = 1000;

const AGENT_STATES: { id: RGBAgentState; label: string }[] = [
  { id: 'boot', label: 'Boot' },
  { id: 'healthy', label: 'Healthy' },
  { id: 'gps_searching', label: 'GPS Searching' },
  { id: 'motion_detected', label: 'Motion Detected' },
  { id: 'snapshot', label: 'Snapshot' },
  { id: 'error', label: 'Error' },
  { id: 'off', label: 'Off' },
];

const EFFECTS: { id: RGBEffectName | null; label: string }[] = [
  { id: null, label: 'Solid' },
  { id: 'blink', label: 'Blink' },
  { id: 'breathe', label: 'Breathe' },
  { id: 'color_cycle', label: 'Color Cycle' },
  { id: 'rainbow', label: 'Rainbow' },
];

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

const hexToTuple = (hex: string): [number, number, number] => {
  const { r, g, b } = hexToRgb(hex);
  return [r, g, b];
};

// The current color always leads. Color Cycle needs more than one color to
// cross-fade, so the presets that differ from it follow.
const effectColors = (effect: RGBEffectName, hex: string): [number, number, number][] | undefined => {
  if (effect === 'rainbow') return undefined;
  if (effect === 'color_cycle') {
    const rest = PRESETS.map((p) => p.hex).filter((p) => p.toLowerCase() !== hex.toLowerCase() && p !== '#ffffff');
    return [hex, ...rest].map(hexToTuple);
  }
  return [hexToTuple(hex)];
};

export const LedColorPanel: React.FC = () => {
  const [hex, setHex] = useState<string>('#ffffff');
  const [brightness, setBrightness] = useState<number>(MAX_BRIGHTNESS);
  const [isOff, setIsOff] = useState<boolean>(true);
  const [effect, setEffect] = useState<RGBEffectName | null>(null);
  const [speed, setSpeed] = useState<number>(DEFAULT_SPEED);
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

  // Sends a solid color, or re-sends the running effect with the new settings
  const sendColor = useCallback(
    (
      nextHex: string,
      nextBrightness: number,
      immediate = false,
      nextEffect: RGBEffectName | null = null,
      nextSpeed: number = DEFAULT_SPEED,
    ) => {
      if (debounceTimer.current) clearTimeout(debounceTimer.current);
      const send = () =>
        run(() =>
          nextEffect
            ? setRgbEffect({
                effect: nextEffect,
                colors: effectColors(nextEffect, nextHex),
                speed: nextSpeed,
                brightness: nextBrightness,
              })
            : setRgbColor({ ...hexToRgb(nextHex), brightness: nextBrightness }),
        );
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
        } else if (data.current_state === 'effect' && data.effect) {
          if (data.effect.colors.length > 0) setHex(rgbToHex(...data.effect.colors[0]));
          setBrightness(Math.min(MAX_BRIGHTNESS, data.effect.brightness));
          setSpeed(data.effect.speed);
          setEffect(data.effect.effect);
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

  useEffect(() => {
    const id = setInterval(async () => {
      if (document.hidden) return;
      // Drop the poll result if a button/slider request started meanwhile
      const seq = requestSeq.current;
      try {
        const data = await fetchRgbStatus();
        if (seq === requestSeq.current) {
          setStatus(data);
          setError(null);
        }
      } catch (err) {
        if (seq === requestSeq.current) {
          setError(err instanceof Error ? err.message : 'Pi agent unreachable');
        }
      }
    }, STATUS_POLL_MS);
    return () => clearInterval(id);
  }, []);

  const handleColorChange = (nextHex: string) => {
    setHex(nextHex);
    setIsOff(false);
    sendColor(nextHex, brightness, false, effect, speed);
  };

  const handleBrightnessChange = (nextBrightness: number) => {
    setBrightness(nextBrightness);
    setIsOff(false);
    sendColor(hex, nextBrightness, false, effect, speed);
  };

  const handlePreset = (presetHex: string) => {
    setHex(presetHex);
    setIsOff(false);
    sendColor(presetHex, brightness, true, effect, speed);
  };

  const handleEffect = (nextEffect: RGBEffectName | null) => {
    setEffect(nextEffect);
    setIsOff(false);
    sendColor(hex, brightness, true, nextEffect, speed);
  };

  const handleSpeedChange = (nextSpeed: number) => {
    setSpeed(nextSpeed);
    if (effect && !isOff) sendColor(hex, brightness, false, effect, nextSpeed);
  };

  // Agent states replace any custom color or effect on the agent
  const handleAgentState = (state: RGBAgentState) => {
    if (debounceTimer.current) clearTimeout(debounceTimer.current);
    setIsOff(true);
    setEffect(null);
    run(() => setRgbState(state));
  };

  const currentState = status?.current_state ?? null;
  const activeEffect = currentState === 'effect' ? (status?.effect?.effect ?? null) : null;
  const isEffectActive = (id: RGBEffectName | null) =>
    id === null ? currentState === 'color' : activeEffect === id;

  const handleOff = () => {
    if (debounceTimer.current) clearTimeout(debounceTimer.current);
    setIsOff(true);
    setEffect(null);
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
          className={`led-swatch${!isOff && effect ? ` led-swatch--${effect}` : ''}`}
          style={{
            ['--led-speed' as string]: `${speed}s`,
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

      <div className="led-effects">
        <div className="led-effects-header">
          <span className="led-field-label font-mono">ANIMATIONS</span>
        </div>
        <div className="led-effect-buttons" role="group" aria-label="Agent LED state">
          {AGENT_STATES.map((st) => {
            const active = currentState === st.id;
            return (
              <button
                key={st.id}
                onClick={() => handleAgentState(st.id)}
                className={`led-preset-btn led-effect-btn${active ? ' is-active' : ''}`}
                aria-pressed={active}
              >
                {st.label}
              </button>
            );
          })}
        </div>
      </div>

      <div className="led-effects">
        <div className="led-effects-header">
          <span className="led-field-label font-mono">EFFECTS</span>
        </div>
        <div className="led-effect-buttons" role="group" aria-label="LED effect">
          {EFFECTS.map((e) => {
            const active = isEffectActive(e.id);
            return (
              <button
                key={e.label}
                onClick={() => handleEffect(e.id)}
                className={`led-preset-btn led-effect-btn${active ? ' is-active' : ''}`}
                aria-pressed={active}
              >
                {e.label}
              </button>
            );
          })}
        </div>
        <label className="led-field">
          <span className="led-field-label font-mono">SPEED {speed.toFixed(1)}s / STEP</span>
          <input
            type="range"
            min={MIN_SPEED}
            max={MAX_SPEED}
            step={0.1}
            value={speed}
            onChange={(e) => handleSpeedChange(Number(e.target.value))}
            className="led-brightness-input"
            aria-label="Effect speed in seconds per step"
          />
        </label>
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
