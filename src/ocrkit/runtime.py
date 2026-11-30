"""运行时引导：把进程重启到 OCRKIT_HOME 里的隔离 venv。

为什么需要这一层
----------------
PaddleOCR 的依赖链（paddlepaddle / paddlex / numpy / opencv）版本咬得很死，
装进系统 Python 很容易和宿主机上别的东西打架。所以本项目**不在系统环境里
装重依赖**，而是单独建一个 venv，脚本启动时自动 re-exec 过去。

副作用是必须处理 PYTHONPATH 污染：如果宿主机（某些平台运行时、IDE、
conda 包装器）把别的 site-packages 塞进了 PYTHONPATH，venv 里的 python 会
优先加载那份 numpy，于是报 ``ModuleNotFoundError: numpy._core``。
这里统一在 re-exec 前把 PYTHONPATH 清掉。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import config

INSTALL_HINT = (
    "运行时未安装。执行：\n"
    "  bash scripts/install.sh\n"
    "或指定安装目录：\n"
    "  OCRKIT_HOME=/your/path bash scripts/install.sh\n"
    "装完后用 doctor 自检：bash scripts/doctor.sh"
)


def in_managed_venv() -> bool:
    try:
        return Path(sys.prefix).resolve() == config.venv_root().resolve()
    except OSError:
        return False


def clean_env() -> dict[str, str]:
    """去掉 PYTHONPATH，返回一份可用于 exec 的环境变量。"""
    return {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}


def reexec_into_venv(cli_module: str, require: str | list[str] | None = "paddleocr") -> None:
    """把当前进程重启到受管 venv。

    cli_module 形如 ``ocrkit.cli_ocr``；require 是「必须能 import 的模块名」
    （可给列表，要求全部可用），已经满足就直接留在当前进程，避免无谓重启。

    注意：调用方必须在 re-exec **之前**把引擎需要的环境变量设好。
    paddlex 在 import 阶段就把缓存路径固化了，import 之后再设无效。
    """
    names = [require] if isinstance(require, str) else list(require or [])
    if names:
        try:
            for name in names:
                __import__(name)
            return
        except Exception:  # noqa: BLE001 - 任何导入失败都说明该重启
            pass

    if in_managed_venv():
        # 已经在受管 venv 里还缺依赖，只能报错
        sys.exit(f"{', '.join(names) or '依赖'} 不可用，但已在受管 venv 中运行。\n{INSTALL_HINT}")

    py = config.venv_python()
    if not py.exists():
        sys.exit(f"找不到 {py}\n{INSTALL_HINT}")

    env = clean_env()
    # 源码目录优先，保证 re-exec 后跑的是同一份代码；已 pip 安装时也能工作
    src_root = str(Path(__file__).resolve().parent.parent)
    prev = os.environ.get("OCRKIT_SRC_ROOT", "")
    env["PYTHONPATH"] = src_root if not prev else f"{src_root}{os.pathsep}{prev}"
    env["OCRKIT_SRC_ROOT"] = src_root
    os.execve(str(py), [str(py), "-m", cli_module, *sys.argv[1:]], env)


def subprocess_env() -> dict[str, str]:
    """调子进程（比如 ocrkit-look 调 ocrkit 取字）时用的环境变量。

    必须带上源码目录，否则「没 pip 安装、直接跑源码」的场景里
    ``python -m ocrkit.cli_ocr`` 会 ModuleNotFoundError。
    只放这一个路径，不放别的 site-packages —— 那才是 PYTHONPATH 污染的来源。
    """
    env = clean_env()
    src_root = os.environ.get("OCRKIT_SRC_ROOT") or str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = src_root
    env["OCRKIT_SRC_ROOT"] = src_root
    return env
