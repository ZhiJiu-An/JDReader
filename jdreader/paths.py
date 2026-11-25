"""运行态目录：数据库与专用 Chrome 配置放在当前用户的数据目录。

可以用环境变量 JDREADER_HOME 覆盖，方便测试或多份数据并存。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

HOME_ENV = "JDREADER_HOME"
REPO_DIR = Path(__file__).resolve().parent.parent
LEGACY_DB = REPO_DIR / "data" / "jdreader.db"
LEGACY_PROFILE = REPO_DIR / ".chrome-profile"


def data_home() -> Path:
    override = os.environ.get(HOME_ENV)
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "JDReader"


def db_path() -> Path:
    return data_home() / "jdreader.db"


def chrome_profile() -> Path:
    """沿用仓库里的旧配置，避免用户重新登录一次。"""
    if LEGACY_PROFILE.is_dir():
        return LEGACY_PROFILE
    return data_home() / "chrome-profile"


def _migrate_legacy_db(target: Path) -> None:
    """首次运行时把仓库里的旧数据库复制过来，原文件保留。"""
    if target.exists() or not LEGACY_DB.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(LEGACY_DB, target)


def ensure_db() -> Path:
    target = db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    _migrate_legacy_db(target)
    return target
