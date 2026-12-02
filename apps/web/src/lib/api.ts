import type { TelemetryResponse } from '../types/telemetry';
import type { CameraStatusResponse, SnapshotResponse } from '../types/camera';
import type { MotionStatusResponse, MotionEvent } from '../types/motion';
import type { RGBStatusResponse, RGBColorRequest, RGBEffectRequest } from '../types/rgb';
import type {
  EnvironmentHistory,
  EnvironmentReading,
  LcdMessageRequest,
  LcdStatus,
  NotificationSettings,
  NotificationStatus,
  NotificationTestResult,
  WeatherCurrent,
} from '../types/home';

const getHost = () =>
  typeof window !== 'undefined' && window.location.hostname
    ? window.location.hostname
    : 'localhost';

const getProtocol = () =>
  typeof window !== 'undefined' && window.location.protocol
    ? window.location.protocol
    : 'http:';

// The agent serves this dashboard, so the API is on the same origin and the
// SameSite=Strict session cookie is sent with every request. In `npm run dev`
// Vite proxies the API paths to the Pi (see vite.config.ts).
export const API_BASE_URL = '';

// Shown in connection messages
export const API_LABEL = typeof window !== 'undefined' ? window.location.host : 'the Pi agent';

export const HAND_API_BASE_URL =
  import.meta.env.VITE_HAND_API_HOST ||
  `${getProtocol()}//${getHost()}:8001`;

// Fired on any 401 so the app can drop back to the login screen
export const UNAUTHORIZED_EVENT = 'fieldtrack:unauthorized';

async function agentFetch(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(`${API_BASE_URL}${path}`, { credentials: 'same-origin', ...init });
  if (response.status === 401 && typeof window !== 'undefined') {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  }
  return response;
}

export interface HealthResponse {
  status: string;
  timestamp: string;
  gps_mode: string;
  serial_connected: boolean;
  camera_online: boolean;
  motion_online: boolean;
  motion_state: string;
  rgb_online: boolean;
  rgb_state: string;
}

export async function fetchHealth(): Promise<HealthResponse> {
  const response = await agentFetch(`/health`);
  if (!response.ok) {
    throw new Error(`HTTP error! status: ${response.status}`);
  }
  return response.json();
}


export async function fetchTelemetry(): Promise<TelemetryResponse> {
  const response = await agentFetch(`/telemetry/current`);
  if (!response.ok) {
    throw new Error(`HTTP error! status: ${response.status}`);
  }
  return response.json();
}

export async function fetchCameraStatus(): Promise<CameraStatusResponse> {
  const response = await agentFetch(`/camera/status`);
  if (!response.ok) {
    throw new Error(`HTTP error! status: ${response.status}`);
  }
  return response.json();
}

export async function captureSnapshot(): Promise<SnapshotResponse> {
  const response = await agentFetch(`/camera/snapshot`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
  });
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    throw new Error(errorData.detail || `HTTP error! status: ${response.status}`);
  }
  return response.json();
}

export function getCameraStreamUrl(streamKey: string | number): string {
  return `${API_BASE_URL}/camera/stream?t=${streamKey}`;
}

export function getSnapshotImageUrl(relativeUrl: string): string {
  if (relativeUrl.startsWith('http')) return relativeUrl;
  return `${API_BASE_URL}${relativeUrl}`;
}

export async function fetchMotionStatus(): Promise<MotionStatusResponse> {
  const response = await agentFetch(`/motion/status`);
  if (!response.ok) {
    throw new Error(`HTTP error! status: ${response.status}`);
  }
  return response.json();
}

export async function fetchMotionEvents(limit = 20): Promise<MotionEvent[]> {
  const response = await agentFetch(`/motion/events?limit=${limit}`);
  if (!response.ok) {
    throw new Error(`HTTP error! status: ${response.status}`);
  }
  return response.json();
}

export async function triggerTestMotionEvent(): Promise<MotionEvent> {
  const response = await agentFetch(`/motion/test`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
  });
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    throw new Error(errorData.detail || `HTTP error! status: ${response.status}`);
  }
  return response.json();
}

// fetch() rejects with a TypeError when the agent can't be reached at all
async function rgbRequest(path: string, init?: RequestInit): Promise<RGBStatusResponse> {
  let response: Response;
  try {
    response = await agentFetch(path, init);
  } catch {
    throw new Error(`Pi agent unreachable at ${API_LABEL}`);
  }
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    const detail = Array.isArray(errorData.detail)
      ? errorData.detail.map((d: { msg?: string }) => d.msg).join(', ')
      : errorData.detail;
    throw new Error(detail || `HTTP error! status: ${response.status}`);
  }
  return response.json();
}

export function fetchRgbStatus(): Promise<RGBStatusResponse> {
  return rgbRequest('/rgb/status');
}

export function setRgbColor(color: RGBColorRequest): Promise<RGBStatusResponse> {
  return rgbRequest('/rgb/color', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(color),
  });
}

export function setRgbEffect(effect: RGBEffectRequest): Promise<RGBStatusResponse> {
  return rgbRequest('/rgb/effect', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify(effect),
  });
}

export type RGBAgentState =
  | 'boot'
  | 'healthy'
  | 'gps_searching'
  | 'motion_detected'
  | 'snapshot'
  | 'error'
  | 'off';

export function setRgbState(state: RGBAgentState): Promise<RGBStatusResponse> {
  return rgbRequest(`/rgb/state/${state}`, { method: 'POST' });
}

export function turnRgbOff(): Promise<RGBStatusResponse> {
  return rgbRequest('/rgb/off', { method: 'POST' });
}

// Shared request helper for the smart-home endpoints: surfaces FastAPI's
// error detail (including 422 validation messages) as the Error message
async function agentRequest<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await agentFetch(path, init);
  } catch {
    throw new Error(`Pi agent unreachable at ${API_LABEL}`);
  }
  if (!response.ok) {
    const errorData = await response.json().catch(() => ({}));
    const detail = Array.isArray(errorData.detail)
      ? errorData.detail.map((d: { msg?: string }) => d.msg).join(', ')
      : errorData.detail;
    throw new Error(detail || `HTTP error! status: ${response.status}`);
  }
  return response.json();
}

const jsonPost = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

export const fetchEnvironment = () => agentRequest<EnvironmentReading>('/environment/current');
export const fetchEnvironmentHistory = (hours = 24) =>
  agentRequest<EnvironmentHistory>(`/environment/history?hours=${hours}`);

export const fetchWeather = () => agentRequest<WeatherCurrent>('/weather/current');

export const fetchLcdStatus = () => agentRequest<LcdStatus>('/lcd/status');
export const sendLcdMessage = (msg: LcdMessageRequest) => agentRequest<LcdStatus>('/lcd/message', jsonPost(msg));
export const clearLcdMessage = () => agentRequest<LcdStatus>('/lcd/message', { method: 'DELETE' });

export const fetchNotificationStatus = () => agentRequest<NotificationStatus>('/notifications/settings');
export const saveNotificationSettings = (settings: NotificationSettings) =>
  agentRequest<NotificationStatus>('/notifications/settings', jsonPost(settings));
export const sendTestNotification = () =>
  agentRequest<NotificationTestResult>('/notifications/test', { method: 'POST' });

// Auth

export interface AuthSession {
  authenticated: boolean;
  expires_at: string | null;
  auth_disabled: boolean;
}

export class LoginError extends Error {
  status: number;
  retryAfter: number | null;
  constructor(message: string, status: number, retryAfter: number | null) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

/** null when not logged in; throws only when the agent can't be reached. */
export async function fetchSession(): Promise<AuthSession | null> {
  let response: Response;
  try {
    response = await fetch('/auth/session', { credentials: 'same-origin', cache: 'no-store' });
  } catch {
    throw new Error(`Pi agent unreachable at ${API_LABEL}`);
  }
  if (response.status === 401) return null;
  if (!response.ok) throw new Error(`HTTP error! status: ${response.status}`);
  return response.json();
}

export async function login(password: string): Promise<AuthSession> {
  let response: Response;
  try {
    response = await fetch('/auth/login', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });
  } catch {
    throw new LoginError(`Pi agent unreachable at ${API_LABEL}`, 0, null);
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const retry = Number(response.headers.get('Retry-After'));
    throw new LoginError(
      typeof data.detail === 'string' ? data.detail : `Login failed (${response.status})`,
      response.status,
      Number.isFinite(retry) && retry > 0 ? retry : null,
    );
  }
  return response.json();
}

export async function logout(): Promise<void> {
  await fetch('/auth/logout', { method: 'POST', credentials: 'same-origin' }).catch(() => undefined);
}
