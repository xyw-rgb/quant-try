"""全局配置与路径约定。"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
STORE_DIR = ROOT / "data" / "store"
CONFIG_PATH = ROOT / "config" / "settings.yaml"


def load_settings(path: str | Path | None = None) -> dict:
    p = Path(path) if path else CONFIG_PATH
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)
