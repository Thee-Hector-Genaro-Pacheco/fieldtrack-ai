import React from 'react';
import { Thermometer, Droplets } from 'lucide-react';
import { fetchEnvironment, fetchEnvironmentHistory } from '../lib/api';
import { usePolling } from '../hooks/usePolling';
import { formatAge, formatTemp, formatTime, type TempUnit } from '../lib/units';
import { TrendChart } from './TrendChart';

interface EnvironmentCardProps {
  unit: TempUnit;
  onUnitChange: (unit: TempUnit) => void;
}

const COMFORT_TEXT = { dry: 'Dry', comfortable: 'Comfortable', humid: 'Humid' } as const;

export const EnvironmentCard: React.FC<EnvironmentCardProps> = ({ unit, onUnitChange }) => {
  const { data: env, error } = usePolling(fetchEnvironment, 5000);
  const { data: history } = usePolling(fetchEnvironmentHistory, 60000);

  const quality = env?.quality ?? 'error';

  return (
    <div className="panel-container home-card environment-card">
      <div className="panel-header home-card-header">
        <div className="home-title-group">
          <Thermometer size={20} className="panel-icon cyan-glow" />
          <h2 className="panel-title">Environment</h2>
        </div>
        <div className="home-header-badges">
          {env?.simulated && <span className="home-badge home-badge-sim">SIMULATED</span>}
          <div className="unit-toggle" role="group" aria-label="Temperature unit">
            {(['F', 'C'] as const).map((u) => (
              <button key={u} className={unit === u ? 'is-active' : ''} aria-pressed={unit === u} onClick={() => onUnitChange(u)}>
                °{u}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="env-readout">
        <div className="env-temp font-mono">{formatTemp(env?.temperature_c, unit)}</div>
        <div className="env-side">
          <div className="env-humidity">
            <Droplets size={18} />
            <span className="font-mono">{env?.humidity_pct != null ? `${env.humidity_pct.toFixed(0)}%` : '--'}</span>
            <span className="env-sub">humidity</span>
          </div>
          {env?.comfort && <span className={`comfort-pill comfort-${env.comfort}`}>{COMFORT_TEXT[env.comfort]}</span>}
        </div>
      </div>

      <TrendChart points={history?.points ?? []} unit={unit} />

      <div className="home-footer font-mono">
        <span className={`quality-dot quality-${quality}`} />
        <span>
          {env ? `${env.sensor} on GPIO${env.gpio_pin} · ${quality.toUpperCase()}` : 'Sensor status unknown'}
        </span>
        <span className="home-footer-right">
          {env?.last_read_at ? `Updated ${formatTime(env.last_read_at)} (${formatAge(env.age_seconds)})` : 'No reading yet'}
        </span>
      </div>
      {(error || (env && quality === 'error' && env.last_error)) && (
        <div className="home-error font-mono">{error ?? `Sensor error: ${env?.last_error}`}</div>
      )}
    </div>
  );
};
