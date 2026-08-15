"""日志与告警（设计文档 5.7）。

notify(level, message) 是唯一的告警入口。
通道：控制台 + 日志文件（live/logs/YYYY-MM-DD.log）+ PushPlus 微信推送。
推送规则：WARNING/ERROR 必推；重要 INFO（如每日信号结果）由调用方 push=True 显式指定。
PushPlus token 从 config/local.yaml 读（pushplus_token），未配置则静默跳过推送。
"""
from __future__ import annotations

import logging
from datetime import datetime

from settings import ROOT

_LEVELS = {"INFO": logging.INFO, "WARNING": logging.WARNING, "ERROR": logging.ERROR}
_PUSH_LEVELS = {"WARNING", "ERROR"}
_logger: logging.Logger | None = None
_pushplus_token: str | None = ...


def get_logger() -> logging.Logger:
    global _logger
    if _logger is None:
        log_dir = ROOT / "live" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger("quant")
        logger.setLevel(logging.INFO)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        ch = logging.StreamHandler()
        ch.setFormatter(fmt)
        fh = logging.FileHandler(log_dir / f"{datetime.now():%Y-%m-%d}.log",
                                 encoding="utf-8")
        fh.setFormatter(fmt)
        logger.addHandler(ch)
        logger.addHandler(fh)
        _logger = logger
    return _logger


def _get_pushplus_token() -> str | None:
    global _pushplus_token
    if _pushplus_token is ...:
        try:
            import yaml
            p = ROOT / "config" / "local.yaml"
            _pushplus_token = (yaml.safe_load(p.read_text(encoding="utf-8"))
                               or {}).get("pushplus_token") if p.exists() else None
        except Exception:
            _pushplus_token = None
    return _pushplus_token


def push_pushplus(title: str, content: str) -> bool:
    """PushPlus 微信推送。失败不抛异常（推送失败不能影响主流程）。"""
    token = _get_pushplus_token()
    if not token:
        return False
    try:
        import requests
        r = requests.post("http://www.pushplus.plus/send", json={
            "token": token, "title": title, "content": content,
            "template": "txt"}, timeout=10)
        return r.status_code == 200
    except Exception:
        return False


def notify(level: str, message: str, push: bool = False) -> None:
    level = level.upper()
    get_logger().log(_LEVELS[level], message)
    if push or level in _PUSH_LEVELS:
        push_pushplus(f"[量化{level}] {message[:30]}", message)
