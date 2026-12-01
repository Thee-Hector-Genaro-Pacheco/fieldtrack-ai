from datetime import datetime
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field
from typing_extensions import Annotated


class DeviceHealth(BaseModel):
    status: str
    gps_mode: str
    serial_connected: bool
    sentences_received: int
    sentences_parsed: int
    parse_errors: int
    reconnect_attempts: int
    last_error: Optional[str]
    cpu_temperature_c: Optional[float]
    uptime_seconds: float
    last_sentence_at: Optional[datetime]
    data_age_seconds: Optional[float]
    # Raw serial bytes read since startup, NMEA or not
    bytes_received: int = 0


class Telemetry(BaseModel):
    fix: bool
    timestamp: Optional[datetime]
    latitude: Optional[float]
    longitude: Optional[float]
    altitude_meters: Optional[float]
    satellites_used: Optional[int]
    satellites_in_view: Optional[int]
    hdop: Optional[float]
    speed_kph: Optional[float]
    source: str
    device_health: DeviceHealth


class CameraStatus(BaseModel):
    online: bool
    device: str
    camera_name: str
    resolution: str
    configured_fps: int
    actual_fps: Optional[float]
    pixel_format: str
    last_frame_at: Optional[datetime]
    last_error: Optional[str]


class SnapshotResponse(BaseModel):
    filename: str
    timestamp: datetime
    width: int
    height: int
    url: str


class MotionStatus(BaseModel):
    online: bool
    current_state: str  # "clear" | "motion"
    initialized: bool
    warming_up: bool
    warmup_remaining_seconds: int
    gpio_pin: int
    auto_snapshot: bool
    cooldown_seconds: float
    last_motion_at: Optional[datetime]
    last_cleared_at: Optional[datetime]
    total_motion_events: int
    last_error: Optional[str]


class MotionEvent(BaseModel):
    id: str
    event_type: str  # "motion_started" | "motion_cleared" | "simulated_motion"
    timestamp: datetime
    motion_state: str  # "motion" | "clear"
    snapshot_filename: Optional[str] = None
    snapshot_url: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    fix: bool = False
    simulated: bool = False


class RGBZoneStatus(BaseModel):
    pixels: List[int]
    color: Optional[List[int]] = None
    brightness: Optional[float] = None


class RGBEffectStatus(BaseModel):
    effect: str
    colors: List[List[int]]
    speed: float
    brightness: float
    zone: str


class RGBStatus(BaseModel):
    online: bool
    mock_mode: bool
    gpio_pin: int
    pixel_count: int
    current_state: str
    brightness: float
    last_error: Optional[str]
    last_updated_at: datetime
    driver: str = "mock"
    color_order: str = "GRB"
    color: Optional[List[int]] = None
    zones: Dict[str, RGBZoneStatus] = {}
    effect: Optional[RGBEffectStatus] = None


class RGBColorRequest(BaseModel):
    r: int = Field(..., ge=0, le=255)
    g: int = Field(..., ge=0, le=255)
    b: int = Field(..., ge=0, le=255)
    brightness: float = Field(0.2, ge=0.0, le=0.2)
    zone: str = Field("fieldtrack", min_length=1, max_length=32, pattern=r"^[a-z0-9_-]+$")


ColorChannel = Annotated[int, Field(ge=0, le=255)]
EffectColor = Annotated[List[ColorChannel], Field(min_length=3, max_length=3)]


class RGBEffectRequest(BaseModel):
    effect: Literal["blink", "breathe", "color_cycle", "rainbow"]
    colors: Optional[Annotated[List[EffectColor], Field(min_length=1, max_length=6)]] = None
    speed: float = Field(1.0, ge=0.1, le=5.0)
    brightness: float = Field(0.2, ge=0.0, le=0.2)
    zone: str = Field("fieldtrack", min_length=1, max_length=32, pattern=r"^[a-z0-9_-]+$")
