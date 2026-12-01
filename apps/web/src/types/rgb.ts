export interface RGBZoneStatus {
  pixels: number[];
  color: [number, number, number] | null;
  brightness: number | null;
}

export type RGBEffectName = 'blink' | 'breathe' | 'color_cycle' | 'rainbow';

export interface RGBEffectStatus {
  effect: RGBEffectName;
  colors: [number, number, number][];
  speed: number;
  brightness: number;
  zone: string;
}

export interface RGBStatusResponse {
  online: boolean;
  mock_mode: boolean;
  gpio_pin: number;
  pixel_count: number;
  current_state: string;
  brightness: number;
  last_error: string | null;
  last_updated_at: string;
  driver: string;
  color_order: string;
  color: [number, number, number] | null;
  zones: Record<string, RGBZoneStatus>;
  effect: RGBEffectStatus | null;
}

export interface RGBColorRequest {
  r: number;
  g: number;
  b: number;
  brightness: number;
  // Defaults to "fieldtrack" (the whole 8-LED module) on the agent
  zone?: string;
}

export interface RGBEffectRequest {
  effect: RGBEffectName;
  // Up to 6 colors; the agent picks defaults when omitted
  colors?: [number, number, number][];
  // Seconds per step, 0.1-5.0
  speed: number;
  brightness: number;
  zone?: string;
}
