import React from 'react';
import { Bell, BellOff, CloudSun, Lightbulb, Monitor, PersonStanding, Thermometer } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import {
  fetchEnvironment,
  fetchLcdStatus,
  fetchMotionStatus,
  fetchNotificationStatus,
  fetchRgbStatus,
  fetchWeather,
} from '../lib/api';
import { usePolling } from '../hooks/usePolling';
import { formatTemp, type TempUnit } from '../lib/units';

// CSS class of the full card each tile opens
export type CardTarget =
  | 'environment-card'
  | 'weather-card'
  | 'motion-panel-container'
  | 'notifications-card'
  | 'led-panel-container'
  | 'lcd-card';

interface TileProps {
  icon: LucideIcon;
  label: string;
  value: string;
  detail?: string;
  tone?: 'ok' | 'warn' | 'alert' | 'muted';
  onClick: () => void;
}

const Tile: React.FC<TileProps> = ({ icon: Icon, label, value, detail, tone = 'ok', onClick }) => (
  <button type="button" className={`summary-tile tone-${tone}`} onClick={onClick}>
    <span className="summary-tile-head font-mono">
      <Icon size={15} aria-hidden /> {label}
    </span>
    <span className="summary-tile-value">{value}</span>
    {detail && <span className="summary-tile-detail font-mono">{detail}</span>}
  </button>
);

const titleCase = (s: string) => s.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());

export const LivingRoomSummary: React.FC<{ unit: TempUnit; onOpen: (target: CardTarget) => void }> = ({ unit, onOpen }) => {
  const { data: env } = usePolling(fetchEnvironment, 5000);
  const { data: weather } = usePolling(fetchWeather, 60000);
  const { data: motion } = usePolling(fetchMotionStatus, 2000);
  const { data: notify } = usePolling(fetchNotificationStatus, 15000);
  const { data: rgb } = usePolling(fetchRgbStatus, 5000);
  const { data: lcd } = usePolling(fetchLcdStatus, 5000);

  const motionActive = motion?.current_state === 'motion';
  const armed = notify?.settings.armed ?? false;
  const ledsOff = !rgb || rgb.current_state === 'off';

  return (
    <div className="summary-grid" aria-label="Living Room at a glance">
      <Tile
        icon={Thermometer}
        label="INDOOR"
        value={formatTemp(env?.temperature_c, unit, 0)}
        detail={
          env
            ? `${env.humidity_pct != null ? `${env.humidity_pct.toFixed(0)}% RH` : '--'}${env.simulated ? ' · SIM' : ''}`
            : undefined
        }
        tone={!env || env.quality === 'error' ? 'muted' : env.quality === 'stale' || env.simulated ? 'warn' : 'ok'}
        onClick={() => onOpen('environment-card')}
      />
      <Tile
        icon={CloudSun}
        label="OUTDOOR"
        value={formatTemp(weather?.temperature_c, unit, 0)}
        detail={weather?.condition ?? (weather?.status === 'unavailable' ? 'Unavailable' : undefined)}
        tone={weather?.temperature_c == null ? 'muted' : weather.stale ? 'warn' : 'ok'}
        onClick={() => onOpen('weather-card')}
      />
      <Tile
        icon={PersonStanding}
        label="MOTION"
        value={motion ? (motionActive ? 'Detected' : 'Clear') : '--'}
        detail={motion?.last_motion_at ? `Last ${new Date(motion.last_motion_at).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })}` : undefined}
        tone={!motion ? 'muted' : motionActive ? 'alert' : 'ok'}
        onClick={() => onOpen('motion-panel-container')}
      />
      <Tile
        icon={armed ? Bell : BellOff}
        label="ALERTS"
        value={notify ? (armed ? 'Armed' : 'Off') : '--'}
        detail={notify?.in_quiet_hours ? 'Quiet hours' : undefined}
        tone={!notify ? 'muted' : armed ? 'ok' : 'warn'}
        onClick={() => onOpen('notifications-card')}
      />
      <Tile
        icon={Lightbulb}
        label="LEDS"
        value={rgb ? (rgb.effect ? titleCase(rgb.effect.effect) : titleCase(rgb.current_state)) : '--'}
        detail={rgb?.mock_mode ? 'Mock' : undefined}
        tone={ledsOff ? 'muted' : 'ok'}
        onClick={() => onOpen('led-panel-container')}
      />
      <Tile
        icon={Monitor}
        label="LCD"
        value={lcd ? (lcd.mode === 'rotation' ? 'Rotating' : lcd.mode === 'message' ? 'Message' : 'Alert') : '--'}
        detail={lcd ? (lcd.hardware_present ? 'Connected' : 'Not found') : undefined}
        tone={!lcd ? 'muted' : lcd.hardware_present ? 'ok' : 'warn'}
        onClick={() => onOpen('lcd-card')}
      />
    </div>
  );
};
