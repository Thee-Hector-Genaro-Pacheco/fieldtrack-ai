// Types for the smart-home endpoints: environment (DHT11), weather, LCD and notifications

export type EnvironmentQuality = 'good' | 'stale' | 'error';
export type Comfort = 'dry' | 'comfortable' | 'humid';

export interface EnvironmentReading {
  temperature_c: number | null;
  humidity_pct: number | null;
  comfort: Comfort | null;
  quality: EnvironmentQuality;
  simulated: boolean;
  sensor: string;
  driver: string;
  gpio_pin: number;
  last_read_at: string | null;
  age_seconds: number | null;
  consecutive_failures: number;
  total_reads: number;
  failed_reads: number;
  last_error: string | null;
}

export interface EnvironmentPoint {
  timestamp: string;
  temperature_c: number;
  humidity_pct: number;
}

export interface EnvironmentHistory {
  hours: number;
  bucket_seconds: number;
  simulated: boolean;
  points: EnvironmentPoint[];
}

export type WeatherIcon =
  | 'clear'
  | 'partly_cloudy'
  | 'cloudy'
  | 'fog'
  | 'drizzle'
  | 'rain'
  | 'snow'
  | 'thunderstorm'
  | 'unknown';

export interface WeatherCurrent {
  status: 'ok' | 'stale' | 'unavailable' | 'no_location' | 'disabled';
  stale: boolean;
  temperature_c: number | null;
  apparent_temperature_c: number | null;
  humidity_pct: number | null;
  wind_speed_kmh: number | null;
  weather_code: number | null;
  condition: string | null;
  icon: WeatherIcon | null;
  is_day: boolean | null;
  high_c: number | null;
  low_c: number | null;
  observed_at: string | null;
  fetched_at: string | null;
  age_seconds: number | null;
  location_source: 'gps' | 'last_gps' | 'config' | null;
  last_error: string | null;
  next_fetch_at: string | null;
  provider: string;
}

export interface LcdStatus {
  enabled: boolean;
  hardware_present: boolean;
  mock_mode: boolean;
  i2c_bus: number;
  i2c_address: string | null;
  line1: string;
  line2: string;
  mode: 'rotation' | 'message' | 'alert';
  page: string | null;
  pages: string[];
  page_seconds: number;
  message_expires_at: string | null;
  alert_expires_at: string | null;
  last_error: string | null;
}

export interface LcdMessageRequest {
  line1: string;
  line2: string;
  duration_seconds: number;
}

export interface NotificationSettings {
  armed: boolean;
  cooldown_seconds: number;
  // Local time on the Pi, "HH:MM"; null disables quiet hours
  quiet_start: string | null;
  quiet_end: string | null;
}

export interface NotificationStatus {
  settings: NotificationSettings;
  providers: string[];
  configured_providers: string[];
  in_quiet_hours: boolean;
  cooldown_remaining_seconds: number;
  last_alert_at: string | null;
  last_result: string | null;
  last_error: string | null;
  last_test_at: string | null;
}

export interface NotificationTestResult {
  sent: boolean;
  providers: string[];
  sent_at: string;
}
