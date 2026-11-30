"""集中配置。

设计原则：**零硬编码**。所有路径、端点、模型名都从环境变量读，
没配就给一个符合 XDG 规范的默认值，绝不假设宿主环境里有任何特定产品、
特定的目录结构，也不假设局域网里有某台机器。

环境变量一览
------------
OCRKIT_HOME            运行时根目录（venv / 模型缓存 / 临时文件）
                       默认 $XDG_DATA_HOME/ocrkit（通常 ~/.local/share/ocrkit）
OCRKIT_PY              建 venv 用的解释器，默认自动探测 python3.12 → python3
OCRKIT_CONFIG_ENV      额外加载的 KEY=VALUE 文件，默认 ~/.config/ocrkit/env
OCRKIT_THREADS         CPU 线程数，默认 8
OCRKIT_MODEL_SOURCE    PaddleX 模型源，默认 BOS（国内可达）；海外可设 HUGGINGFACE
LOCAL_VLM_URL          局域网视觉模型端点（OpenAI 兼容），默认空
LOCAL_VLM_MODEL        局域网视觉模型名，默认空
LOCAL_VLM_API_KEY      局域网端点 key，默认 omlx（多数本地服务只是占位）
ZHIPU_API_KEY / DASHSCOPE_API_KEY / MOONSHOT_API_KEY
                       云端 provider 的 key
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP = "ocrkit"


# ------------------------------------------------------------------ 路径
def data_home() -> Path:
    """运行时根目录：venv、模型缓存、临时文件都放这里。"""
    env = os.environ.get("OCRKIT_HOME", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    base = os.environ.get("XDG_DATA_HOME", "").strip()
    root = Path(base).expanduser() if base else Path.home() / ".local" / "share"
    return (root / APP).resolve()


def venv_root() -> Path:
    return data_home() / "venv"


def venv_python() -> Path:
    if sys.platform == "win32":
        return venv_root() / "Scripts" / "python.exe"
    return venv_root() / "bin" / "python"


def model_dir() -> Path:
    return data_home() / "models"


def tmp_dir() -> Path:
    p = data_home() / "tmp"
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_env_file() -> Path:
    env = os.environ.get("OCRKIT_CONFIG_ENV", "").strip()
    if env:
        return Path(env).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / APP / "env"


# ------------------------------------------------------------------ 数值
def threads() -> int:
    try:
        return max(1, int(os.environ.get("OCRKIT_THREADS", "8")))
    except ValueError:
        return 8


def model_source() -> str:
    return os.environ.get("OCRKIT_MODEL_SOURCE", "BOS").strip() or "BOS"


# ------------------------------------------------------------------ env 文件
def load_env_file(path: Path | None = None) -> list[str]:
    """加载 KEY=VALUE 配置文件，**不覆盖**已存在的环境变量。

    返回实际写入的键名列表，便于 --dry-run 类输出里展示来源。
    解析规则故意做得极简：忽略空行与 # 注释，值两侧引号会剥掉。
    """
    p = path or config_env_file()
    if not p.is_file():
        return []
    loaded: list[str] = []
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded
