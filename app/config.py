"""应用运行时配置模块。"""

from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """全局运行配置，优先从环境变量或 .env 读取。"""

    model_config = SettingsConfigDict(
        env_prefix="MODEL_PROBE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8790
    data_dir: str = "data"
    default_timeout: float = 25.0
    max_concurrency: int = 12
    enable_scheduler: bool = True

    @property
    def project_root(self) -> Path:
        """返回项目根目录路径。"""
        return Path(__file__).resolve().parent.parent

    @property
    def resolved_data_dir(self) -> Path:
        """返回绝对数据目录路径。"""
        raw = Path(self.data_dir)
        return raw if raw.is_absolute() else (self.project_root / raw)

    @property
    def db_path(self) -> Path:
        """返回 SQLite 数据库文件路径。"""
        return self.resolved_data_dir / "model_probe.db"

    @property
    def frontend_dist_dir(self) -> Path:
        """返回前端构建产物目录路径。"""
        return self.project_root / "app" / "static" / "dist"


settings = Settings()
