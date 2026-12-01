export interface RGBZoneStatus {
  pixels: number[];
  color: [number, number, number] | null;
  brightness: number | null;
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
}

export interface RGBColorRequest {
  r: number;
  g: number;
  b: number;
  brightness: number;
  // Defaults to "fieldtrack" (the whole 8-LED module) on the agent
  zone?: string;
}
