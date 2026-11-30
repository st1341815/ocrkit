"""``ocrkit`` 命令行入口。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import config, runtime


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ocrkit",
        description="本地 OCR（PaddleOCR PP-OCRv6 / PP-StructureV3）—— 图片、PDF 转文本/表格，纯本地推理。",
        epilog="首次运行会自动下载模型（约 300MB，doc 模式全套约 1GB）。",
    )
    ap.add_argument("inputs", nargs="+", help="图片或 PDF 路径，也可以是目录")
    ap.add_argument("--mode", choices=["text", "doc"], default="text",
                    help="text=全页文本+坐标（快，默认）；doc=版面还原 Markdown（慢 10 倍）")
    ap.add_argument("--lang", default="ch", help="识别语言，默认 ch（中英混排）")
    ap.add_argument("--scale", type=float, default=None, help="预放大倍数，默认小图自动 2x")
    ap.add_argument("--threads", type=int, default=config.threads(), help=f"CPU 线程，默认 {config.threads()}")
    ap.add_argument("--min-score", type=float, default=0.0, help="置信度低于该值的文本会被引擎丢弃")
    ap.add_argument("--pdf-page", type=int, default=None, help="只处理 PDF 的某一页（0 起）")
    ap.add_argument("--json", dest="json_out", default="", help="把完整结果写到 JSON 文件")
    ap.add_argument("--raw", action="store_true", help="逐框输出，不做行聚类")
    ap.add_argument("--md", action="store_true", help="text 模式输出 Markdown 段落")
    ap.add_argument("--det-box-thresh", type=float, default=0.6,
                    help="文本框检测阈值，默认 0.6；淡图/小字可降到 0.4")
    ap.add_argument("--show-fixes", action=argparse.BooleanOptionalAction, default=True,
                    help="标注被自动纠正的字段（默认开，--no-show-fixes 关闭）")
    ap.add_argument("--orientation", action="store_true", help="启用方向分类（慢，方向乱的扫描件再加）")
    ap.add_argument("--formula", action="store_true", help="doc 模式加公式识别（很慢）")
    ap.add_argument("--seal", action="store_true", help="doc 模式加印章识别")
    ap.add_argument("--no-table", action="store_true", help="doc 模式关闭表格识别")
    ap.add_argument("--out-dir", default="", help="doc 模式 Markdown/图片输出目录")
    return ap


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    config.load_env_file()

    # 顺序很重要：paddlex 在 import 时固化模型缓存路径，
    # 所以环境变量必须在 re-exec / import 之前设好。
    from . import engine_ocr

    engine_ocr.prepare_env()
    runtime.reexec_into_venv("ocrkit.cli_ocr", require="paddleocr")

    paths = engine_ocr.gather_inputs(args.inputs)
    results = engine_ocr.run_doc(paths, args) if args.mode == "doc" else engine_ocr.run_text(paths, args)
    print(engine_ocr.render(results, args))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[json] {args.json_out}")


if __name__ == "__main__":
    main()
