import React, { useState } from 'react';
import { LivingRoomSummary, type CardTarget } from './LivingRoomSummary';
import { useTelemetry } from '../hooks/useTelemetry';
import { useApiHealth } from '../hooks/useApiHealth';
import { API_LABEL } from '../lib/api';
import { Header } from './Header';
import { PositionPanel } from './PositionPanel';
import { DeviceHealthPanel } from './DeviceHealthPanel';
import { MapPanel } from './MapPanel';
import { CameraPanel } from './CameraPanel';
import { MotionPanel } from './MotionPanel';
import { HandCounterPanel } from './HandCounterPanel';
import { LedColorPanel } from './LedColorPanel';
import { EnvironmentCard } from './EnvironmentCard';
import { WeatherCard } from './WeatherCard';
import { LcdCard } from './LcdCard';
import { NotificationsCard } from './NotificationsCard';
import type { TempUnit } from '../lib/units';
import { AlertTriangle, ShieldAlert, AlertCircle, WifiOff, Terminal, Sofa, Server, LayoutGrid, Rows3 } from 'lucide-react';

const UNIT_KEY = 'fieldtrack.tempUnit';

const VIEW_KEY = 'fieldtrack.livingRoomView';
type RoomView = 'compact' | 'full';
type Section = 'living' | 'system';

const PHONE_QUERY = '(max-width: 760px)';

const readView = (): RoomView => {
  try {
    const saved = localStorage.getItem(VIEW_KEY);
    if (saved === 'compact' || saved === 'full') return saved;
  } catch {
    // fall through to the screen-size default
  }
  return typeof window !== 'undefined' && window.matchMedia(PHONE_QUERY).matches ? 'compact' : 'full';
};

const readUnit = (): TempUnit => {
  try {
    return localStorage.getItem(UNIT_KEY) === 'C' ? 'C' : 'F';
  } catch {
    return 'F';
  }
};

export const TelemetryDashboard: React.FC<{ onLogout?: () => void }> = ({ onLogout }) => {
  const [unit, setUnitState] = useState<TempUnit>(readUnit);
  const [view, setViewState] = useState<RoomView>(readView);
  // Phones show one section at a time (tabs); wider screens show both
  const [section, setSection] = useState<Section>('living');
  const setView = (next: RoomView) => {
    setViewState(next);
    try {
      localStorage.setItem(VIEW_KEY, next);
    } catch {
      // Not persisted; fine for this visit
    }
  };
  const openCard = (target: CardTarget) => {
    setView('full');
    // Wait for the full grid to render, then bring the card into view
    requestAnimationFrame(() =>
      document.querySelector(`.${target}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' }),
    );
  };
  const setUnit = (next: TempUnit) => {
    setUnitState(next);
    try {
      localStorage.setItem(UNIT_KEY, next);
    } catch {
      // Storage unavailable (private mode); the toggle still works for this visit
    }
  };
  const { data, loading: telemetryLoading } = useTelemetry(2000);
  const apiHealth = useApiHealth(3000, 3);

  const isConnected = apiHealth.isConnected;
  const loading = telemetryLoading && apiHealth.loading;

  // Computed states
  const serialDisconnected = data && !data.device_health.serial_connected;
  const dataAge = data?.device_health.data_age_seconds;
  const isStale = data && dataAge !== null && dataAge !== undefined && dataAge > 5.0;
  const hasParseErrors = data && data.device_health.parse_errors > 0;

  // Render initial loading state when no data exists yet and bootstrapping health check
  if (loading && !data) {
    return (
      <div className="loading-container">
        <div className="loading-glow"></div>
        <div className="loading-content">
          <div className="loading-spinner"></div>
          <h2 className="loading-title">BOOTSTRAPPING Edge Services</h2>
          <p className="loading-subtitle">Establishing connection to FieldTrack AI Pi Agent at <code>{API_LABEL}</code>...</p>
          <div className="loading-bar">
            <div className="loading-bar-fill"></div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="dashboard-container">
      <Header data={data} isConnected={isConnected} onLogout={onLogout} />

      {/* Dev Diagnostics Panel */}
      {import.meta.env.DEV && (
        <div className="dev-diagnostics-bar font-mono text-xs" style={{ margin: '0.75rem 0', padding: '0.6rem 1rem', background: 'rgba(15, 23, 42, 0.85)', border: '1px solid rgba(6, 182, 212, 0.3)', borderRadius: '6px', color: '#67e8f9' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', fontWeight: 700, marginBottom: '0.35rem', color: '#22d3ee' }}>
            <Terminal size={14} />
            <span>DEV DIAGNOSTICS</span>
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '1.25rem' }}>
            <div><span style={{ color: '#94a3b8' }}>API URL:</span> {apiHealth.apiUrl}</div>
            <div><span style={{ color: '#94a3b8' }}>Health Status:</span> {apiHealth.health?.status || 'N/A'}</div>
            <div><span style={{ color: '#94a3b8' }}>Consecutive Failures:</span> {apiHealth.consecutiveFailures}</div>
            <div><span style={{ color: '#94a3b8' }}>Last Success:</span> {apiHealth.lastSuccessTime ? apiHealth.lastSuccessTime.toLocaleTimeString() : 'None'}</div>
            <div><span style={{ color: '#94a3b8' }}>Telemetry Source:</span> {data?.source ? data.source.toUpperCase() : 'UNKNOWN'}</div>
          </div>
        </div>
      )}

      {/* System Warning Banners */}
      <div className="alerts-container">
        {!isConnected && (
          <div className="alert-banner alert-danger animate-pulse">
            <WifiOff size={18} className="alert-icon" />
            <div className="alert-text">
              <strong>API Connection Loss:</strong> Unable to connect to Pi Agent. Please verify the agent service is running at <code>{API_LABEL}</code>.
            </div>
          </div>
        )}

        {isConnected && serialDisconnected && (
          <div className="alert-banner alert-danger">
            <AlertTriangle size={18} className="alert-icon" />
            <div className="alert-text">
              <strong>UART Link Fault:</strong> Raspberry Pi serial port disconnected. GPS module might be unplugged or misconfigured.
            </div>
          </div>
        )}

        {isConnected && isStale && (
          <div className="alert-banner alert-warning animate-pulse">
            <AlertCircle size={18} className="alert-icon" />
            <div className="alert-text">
              <strong>Stale Telemetry:</strong> No GPS NMEA sentences received for {dataAge?.toFixed(1) ?? 'N/A'}s (threshold: 5s). Position data may be outdated.
            </div>
          </div>
        )}

        {isConnected && hasParseErrors && (
          <div className="alert-banner alert-warning">
            <ShieldAlert size={18} className="alert-icon" />
            <div className="alert-text">
              <strong>Checksum/Parsing Errors:</strong> The parser detected {data?.device_health.parse_errors} sentence errors. Check baud rate or serial connection quality.
            </div>
          </div>
        )}
      </div>

      <nav className="section-tabs" role="tablist" aria-label="Rooms">
        <button role="tab" aria-selected={section === 'living'} className={section === 'living' ? 'is-active' : ''} onClick={() => setSection('living')}>
          <Sofa size={18} /> Living Room
        </button>
        <button role="tab" aria-selected={section === 'system'} className={section === 'system' ? 'is-active' : ''} onClick={() => setSection('system')}>
          <Server size={18} /> System
        </button>
      </nav>

      <main className="home-sections">
        <section className={`home-section${section === 'living' ? '' : ' is-hidden-phone'}`} aria-labelledby="room-living">
          <header className="home-section-header">
            <Sofa size={22} className="cyan-glow" />
            <h2 id="room-living" className="home-section-title">Living Room</h2>
            <div className="view-toggle" role="group" aria-label="Living Room view">
              <button aria-pressed={view === 'compact'} className={view === 'compact' ? 'is-active' : ''} onClick={() => setView('compact')}>
                <Rows3 size={16} /> Compact
              </button>
              <button aria-pressed={view === 'full'} className={view === 'full' ? 'is-active' : ''} onClick={() => setView('full')}>
                <LayoutGrid size={16} /> Full
              </button>
            </div>
          </header>
          {view === 'compact' ? (
            <div className="compact-room">
              <LivingRoomSummary unit={unit} onOpen={openCard} />
              <CameraPanel />
            </div>
          ) : (
            <div className="dashboard-grid">
              <EnvironmentCard unit={unit} onUnitChange={setUnit} />
              <WeatherCard unit={unit} />
              <LcdCard />
              <LedColorPanel />
              <MotionPanel />
              <NotificationsCard />
              <HandCounterPanel />
              <CameraPanel />
            </div>
          )}
        </section>

        <section className={`home-section${section === 'system' ? '' : ' is-hidden-phone'}`} aria-labelledby="room-system">
          <header className="home-section-header">
            <Server size={22} className="orange-glow" />
            <h2 id="room-system" className="home-section-title">System</h2>
          </header>
          <div className="dashboard-grid">
            <PositionPanel data={data} loading={loading} />
            <DeviceHealthPanel data={data} loading={loading} />
            <MapPanel data={data} loading={loading} />
          </div>
        </section>
      </main>

      {/* Privacy Notice Banner */}
      <div className="privacy-banner">
        <div className="privacy-badge">PRIVACY NOTICE</div>
        <p className="privacy-text">
          GPS coordinates are processed securely. In public demo mode, coordinates may be rounded or altered to protect privacy.
        </p>
      </div>
    </div>
  );
};
