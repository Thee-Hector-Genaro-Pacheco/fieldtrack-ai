export type TempUnit = 'C' | 'F';

export const toUnit = (c: number, unit: TempUnit) => (unit === 'F' ? (c * 9) / 5 + 32 : c);

export const formatTemp = (c: number | null | undefined, unit: TempUnit, digits = 1) =>
  c === null || c === undefined ? '--' : `${toUnit(c, unit).toFixed(digits)}°${unit}`;

export const formatTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : 'never';

export const formatAge = (seconds: number | null | undefined) => {
  if (seconds === null || seconds === undefined) return '';
  if (seconds < 60) return `${Math.round(seconds)}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  return `${Math.round(seconds / 3600)}h ago`;
};
