"""ocrkit —— 本地 OCR + 视觉模型双通道读图。

两个命令：
  ``ocrkit``      纯本地 OCR，取字取坐标，零成本不出网
  ``ocrkit-look`` 视觉模型读图，理解关系/结构；可复用本地 OCR 结果压住编造
"""
from __future__ import annotations

__version__ = "1.0.0"
__all__ = ["__version__"]
