import React from 'react';
import {
  Sun,
  Moon,
  CloudSun,
  CloudMoon,
  Cloud,
  CloudFog,
  CloudDrizzle,
  CloudRain,
  CloudSnow,
  CloudLightning,
  CloudOff,
  Wind,
  Droplets,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { fetchWeather } from '../lib/api';
import { usePolling } from '../hooks/usePolling';
import { formatTemp, formatTime, type TempUnit } from '../lib/units';
import type { WeatherIcon } from '../types/home';

const ICONS: Record<WeatherIcon, [LucideIcon, LucideIcon]> = {
  // [day, night]
  clear: [Sun, Moon],
  partly_cloudy: [CloudSun, CloudMoon],
  cloudy: [Cloud, Cloud],
  fog: [CloudFog, CloudFog],
  drizzle: [CloudDrizzle, CloudDrizzle],
  rain: [CloudRain, CloudRain],
  snow: [CloudSnow, CloudSnow],
  thunderstorm: [CloudLightning, CloudLightning],
  unknown: [Cloud, Cloud],
};

const LOCATION_TEXT = { gps: 'GPS', last_gps: 'last GPS fix', config: 'configured location' } as const;

export const WeatherCard: React.FC<{ unit: TempUnit }> = ({ unit }) => {
  const { data: w, error } = usePolling(fetchWeather, 60000);

  const hasData = w?.temperature_c != null;
  const [DayIcon, NightIcon] = ICONS[w?.icon ?? 'unknown'];
  const Icon = hasData ? (w?.is_day === false ? NightIcon : DayIcon) : CloudOff;

  let emptyText = 'Loading weather…';
  if (w?.status === 'no_location') emptyText = 'Waiting for a GPS fix (or set WEATHER_LAT/WEATHER_LON)';
  else if (w?.status === 'unavailable') emptyText = 'Weather service unreachable';
  else if (w?.status === 'disabled') emptyText = 'Weather disabled on the agent';

  return (
    <div className="panel-container home-card weather-card">
      <div className="panel-header home-card-header">
        <div className="home-title-group">
          <CloudSun size={20} className="panel-icon orange-glow" />
          <h2 className="panel-title">Outdoor Weather</h2>
        </div>
        {w?.stale && <span className="home-badge home-badge-stale">STALE</span>}
      </div>

      {hasData ? (
        <div className="weather-readout">
          <Icon size={56} className="weather-icon" aria-hidden />
          <div>
            <div className="weather-temp font-mono">{formatTemp(w!.temperature_c, unit, 0)}</div>
            <div className="weather-condition">{w!.condition}</div>
          </div>
          <div className="weather-meta font-mono">
            <div>
              H {formatTemp(w!.high_c, unit, 0)} · L {formatTemp(w!.low_c, unit, 0)}
            </div>
            {w!.humidity_pct != null && (
              <div>
                <Droplets size={13} /> {w!.humidity_pct.toFixed(0)}%
              </div>
            )}
            {w!.wind_speed_kmh != null && (
              <div>
                <Wind size={13} /> {w!.wind_speed_kmh.toFixed(0)} km/h
              </div>
            )}
          </div>
        </div>
      ) : (
        <div className="home-empty font-mono">{error ?? emptyText}</div>
      )}

      <div className="home-footer font-mono">
        <span>
          Open-Meteo{w?.location_source ? ` · ${LOCATION_TEXT[w.location_source]} (~1 km)` : ''}
        </span>
        <span className="home-footer-right">Updated {formatTime(w?.fetched_at)}</span>
      </div>
      {w?.stale && w.last_error && <div className="home-error font-mono">{w.last_error}</div>}
    </div>
  );
};
