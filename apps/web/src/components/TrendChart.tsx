import React, { useMemo, useState } from 'react';
import type { EnvironmentPoint } from '../types/home';
import { toUnit, type TempUnit } from '../lib/units';

interface TrendChartProps {
  points: EnvironmentPoint[];
  unit: TempUnit;
  hours?: number;
}

const W = 600;
const H = 160;
const PAD = { top: 12, right: 40, bottom: 22, left: 40 };

// 24-hour trend: temperature (left axis, solid cyan) and humidity (right axis, dashed orange)
export const TrendChart: React.FC<TrendChartProps> = ({ points, unit, hours = 24 }) => {
  const [hover, setHover] = useState<number | null>(null);

  const chart = useMemo(() => {
    if (points.length < 2) return null;
    const now = Date.now();
    const t0 = now - hours * 3600_000;
    const xs = points.map((p) => new Date(p.timestamp).getTime());
    const temps = points.map((p) => toUnit(p.temperature_c, unit));
    const hums = points.map((p) => p.humidity_pct);

    const pad = (lo: number, hi: number, min: number) => {
      const span = Math.max(hi - lo, min);
      const mid = (hi + lo) / 2;
      return [mid - span / 2 - span * 0.1, mid + span / 2 + span * 0.1];
    };
    const [tMin, tMax] = pad(Math.min(...temps), Math.max(...temps), unit === 'F' ? 4 : 2);
    const [hMin, hMax] = pad(Math.min(...hums), Math.max(...hums), 10);

    const iw = W - PAD.left - PAD.right;
    const ih = H - PAD.top - PAD.bottom;
    const x = (t: number) => PAD.left + ((t - t0) / (now - t0)) * iw;
    const yT = (v: number) => PAD.top + (1 - (v - tMin) / (tMax - tMin)) * ih;
    const yH = (v: number) => PAD.top + (1 - (v - hMin) / (hMax - hMin)) * ih;

    const line = (ys: number[], y: (v: number) => number) =>
      ys.map((v, i) => `${i ? 'L' : 'M'}${x(xs[i]).toFixed(1)},${y(v).toFixed(1)}`).join(' ');

    return { xs, temps, hums, x, yT, yH, tMin, tMax, hMin, hMax, tempPath: line(temps, yT), humPath: line(hums, yH), t0, now };
  }, [points, unit, hours]);

  if (!chart) {
    return <div className="trend-empty font-mono">Collecting readings… the trend appears after a couple of minutes.</div>;
  }

  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - rect.left) / rect.width) * W;
    let best = 0;
    for (let i = 1; i < chart.xs.length; i++) {
      if (Math.abs(chart.x(chart.xs[i]) - px) < Math.abs(chart.x(chart.xs[best]) - px)) best = i;
    }
    setHover(best);
  };

  const ticks = [0, 6, 12, 18, 24].map((h) => chart.t0 + h * 3600_000 * (hours / 24));
  const hp = hover !== null ? { x: chart.x(chart.xs[hover]), t: chart.temps[hover], h: chart.hums[hover], ts: chart.xs[hover] } : null;

  return (
    <div className="trend-chart">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        role="img"
        aria-label={`Temperature and humidity over the last ${hours} hours`}
        onMouseMove={onMove}
        onMouseLeave={() => setHover(null)}
      >
        {[0, 0.5, 1].map((f) => (
          <line
            key={f}
            x1={PAD.left}
            x2={W - PAD.right}
            y1={PAD.top + f * (H - PAD.top - PAD.bottom)}
            y2={PAD.top + f * (H - PAD.top - PAD.bottom)}
            className="trend-grid"
          />
        ))}
        <text x={PAD.left - 6} y={PAD.top + 4} className="trend-axis trend-axis-temp" textAnchor="end">
          {chart.tMax.toFixed(0)}°
        </text>
        <text x={PAD.left - 6} y={H - PAD.bottom} className="trend-axis trend-axis-temp" textAnchor="end">
          {chart.tMin.toFixed(0)}°
        </text>
        <text x={W - PAD.right + 6} y={PAD.top + 4} className="trend-axis trend-axis-hum">
          {chart.hMax.toFixed(0)}%
        </text>
        <text x={W - PAD.right + 6} y={H - PAD.bottom} className="trend-axis trend-axis-hum">
          {chart.hMin.toFixed(0)}%
        </text>
        {ticks.map((t, i) => (
          <text key={t} x={chart.x(t)} y={H - 6} className="trend-axis" textAnchor={i === 0 ? 'start' : i === 4 ? 'end' : 'middle'}>
            {i === 4 ? 'now' : `-${Math.round((hours * (4 - i)) / 4)}h`}
          </text>
        ))}
        <path d={chart.humPath} className="trend-line-hum" />
        <path d={chart.tempPath} className="trend-line-temp" />
        {hp && (
          <g>
            <line x1={hp.x} x2={hp.x} y1={PAD.top} y2={H - PAD.bottom} className="trend-cursor" />
            <circle cx={hp.x} cy={chart.yT(hp.t)} r={4} className="trend-dot-temp" />
            <circle cx={hp.x} cy={chart.yH(hp.h)} r={4} className="trend-dot-hum" />
          </g>
        )}
      </svg>
      <div className="trend-legend font-mono">
        <span className="trend-key trend-key-temp">Temperature</span>
        <span className="trend-key trend-key-hum">Humidity</span>
        {hp && (
          <span className="trend-readout">
            {new Date(hp.ts).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })} · {hp.t.toFixed(1)}°{unit} ·{' '}
            {hp.h.toFixed(0)}%
          </span>
        )}
      </div>
    </div>
  );
};
