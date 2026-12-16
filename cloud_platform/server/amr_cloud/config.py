from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_prefix="CLOUD_")

    db_url: str = "sqlite:///./data/cloud.db"
    data_dir: Path = Path("./data")
    web_dist: Path = Path("../web/dist")
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    admin_username: str = "admin"
    admin_password_hash: str = ""
    session_secret: str = Field(min_length=32)
    session_ttl_hours: int = 8
    environment: str = "development"
    secure_cookies: bool = True
    status_stale_s: int = 3
    robot_offline_s: int = 15
    offline_timeout_s: int = 15
    traj_points: int = 300
    # 轨迹采样间隔（毫秒）：位姿提频到 10 Hz 后，按位姿时刻节流，
    # 避免 300 点窗口被压缩到几十秒；静止时也不重复记录同一点。
    traj_sample_ms: int = 500
    map_max_mb: int = 50
    task_delivery_timeout_s: int = 30
    mqtt_host: str = "127.0.0.1"
    mqtt_port: int = 8883
    mqtt_tls: bool = True
    mqtt_protocol: str = "mqttv5"
    mqtt_username: str = "cloud"
    mqtt_password: str = ""
    mqtt_ca_file: str | None = None
    public_mqtt_host: str = "mqtt.example.com"
    public_https_base: str = "https://cloud.example.com"
    mqtt_lease_days: int = 90
    emqx_api_url: str | None = None
    emqx_api_user: str = "admin"
    emqx_api_password: str = ""
    dev_mock: bool = False

    @field_validator("session_secret")
    @classmethod
    def secret_must_be_real(cls, value: str) -> str:
        if value.startswith("change-me"):
            raise ValueError("CLOUD_SESSION_SECRET 必须替换为随机密钥")
        return value

    @property
    def database_url(self) -> str:
        if self.db_url.startswith("sqlite"):
            self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.db_url

    @property
    def map_dir(self) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return self.data_dir / "maps"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.dev_mock and "production" in settings.environment.lower():
        raise ValueError("CLOUD_DEV_MOCK 不得在生产环境启用")
    return settings


# Kept separate from pydantic fields so a missing production sentinel cannot silently pass.
Settings.model_rebuild()
