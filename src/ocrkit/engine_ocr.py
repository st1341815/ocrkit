"""OCR 引擎：PP-OCRv6（text）与 PP-StructureV3（doc）。

两种模式的取舍在代码里是硬边界，不要试图用 doc 处理截图：
PP-StructureV3 的版面分析会把「示意图 / 拓扑图 / UI 截图」整页判成 figure，
输出只有一个 <img> 占位，零文本。这类图必须走 text。
"""
from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

from . import config
from .layout import cluster_rows, fix_numeric_segments

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif"}
PDF_EXT = {".pdf"}


def prepare_env() -> None:
    """引擎启动前必须设好的环境变量。"""
    os.environ.setdefault("PADDLE_PDX_MODEL_SOURCE", config.model_source())
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(config.model_dir()))
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    # paddlepaddle 3.3 的 oneDNN 执行器对部分模型会抛
    # ConvertPirAttribute2RuntimeAttribute，关掉 MKLDNN 才能跑。
    # 别打开，这不是性能开关，是崩溃开关。
    os.environ.setdefault("FLAGS_use_mkldnn", "0")


def gather_inputs(raw: list[str]) -> list[Path]:
    out: list[Path] = []
    for item in raw:
        p = Path(item).expanduser()
        if p.is_dir():
            out.extend(sorted(q for q in p.iterdir() if q.suffix.lower() in IMAGE_EXT | PDF_EXT))
        elif p.exists():
            out.append(p)
        else:
            raise SystemExit(f"输入不存在: {item}")
    if not out:
        raise SystemExit("没有找到可处理的图片/PDF")
    return out


def prep_image(path: Path, scale: float | None) -> tuple[str, float, tuple[int, int]]:
    """小图自动放大，坐标随后按 scale 还原回原图坐标系。

    默认策略：长边 < 1200px 的图放大 2 倍。实测这个阈值能覆盖绝大多数
    手机截图和小字截图，又不至于把正常尺寸的图白白放大拖慢速度。
    """
    from PIL import Image

    if path.suffix.lower() in PDF_EXT:
        return str(path), 1.0, (0, 0)
    img = Image.open(path)
    w, h = img.size
    if scale is None:
        scale = 2.0 if max(w, h) < 1200 else 1.0
    if scale == 1.0:
        return str(path), 1.0, (w, h)
    out = config.tmp_dir() / f"{path.stem}_x{scale:g}{path.suffix or '.png'}"
    img.convert("RGB").resize((int(w * scale), int(h * scale)), Image.LANCZOS).save(out)
    return str(out), scale, (int(w * scale), int(h * scale))


# ---------------------------------------------------------------- text 模式
def run_text(paths: list[Path], args: argparse.Namespace) -> list[dict]:
    from paddleocr import PaddleOCR

    engine = PaddleOCR(
        lang=args.lang,
        use_doc_orientation_classify=args.orientation,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        enable_mkldnn=False,
        cpu_threads=args.threads,
        text_rec_score_thresh=args.min_score,
        text_det_box_thresh=args.det_box_thresh,
    )
    results: list[dict] = []
    for path in paths:
        if path.suffix.lower() in PDF_EXT:
            from pypdfium2 import PdfDocument

            pdf = PdfDocument(str(path))
            pages = range(len(pdf)) if args.pdf_page is None else [args.pdf_page]
            for pi in pages:
                tmp = config.tmp_dir() / f"{path.stem}_p{pi}.png"
                pdf[pi].render(scale=2.0).to_pil().save(tmp)
                results.append(_ocr_one(engine, tmp, path, pi, 1.0, args))
        else:
            src, scale, size = prep_image(path, args.scale)
            results.append(_ocr_one(engine, Path(src), path, None, scale, args))
    return results


def _ocr_one(engine, src: Path, origin: Path, page: int | None, scale: float, args) -> dict:
    out = engine.predict(str(src))
    boxes: list[dict] = []
    for res in out:
        d = res.json["res"]
        polys = d.get("rec_polys") or d.get("dt_polys") or []
        for poly, text, score in zip(polys, d["rec_texts"], d["rec_scores"]):
            xs = [float(p[0]) / scale for p in poly]
            ys = [float(p[1]) / scale for p in poly]
            text2, fixed = fix_numeric_segments(text)
            boxes.append(
                {
                    "x": int(min(xs)),
                    "y": int(min(ys)),
                    "w": int(max(xs) - min(xs)),
                    "h": int(max(ys) - min(ys)),
                    "cx": (min(xs) + max(xs)) / 2,
                    "cy": (min(ys) + max(ys)) / 2,
                    "text": text2,
                    "raw": text,
                    "score": round(float(score), 4),
                    "corrected": fixed,
                }
            )
    rows = cluster_rows(boxes)
    keys = ("x", "y", "w", "h", "text", "raw", "score", "corrected")
    return {
        "source": str(origin),
        "page": page,
        "mode": "text",
        "n_boxes": len(boxes),
        "rows": [[{k: b[k] for k in keys} for b in r] for r in rows],
    }


# ---------------------------------------------------------------- doc 模式
def run_doc(paths: list[Path], args: argparse.Namespace) -> list[dict]:
    from paddleocr import PPStructureV3

    pipeline = PPStructureV3(
        enable_mkldnn=False,
        cpu_threads=args.threads,
        use_doc_orientation_classify=args.orientation,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        use_formula_recognition=args.formula,
        use_table_recognition=not args.no_table,
        use_chart_recognition=False,
        use_seal_recognition=args.seal,
    )
    out_dir = Path(args.out_dir) if args.out_dir else Path.cwd() / "ocr_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    for path in paths:
        src, scale, _ = prep_image(path, args.scale)
        for res in pipeline.predict(src):
            res.save_to_markdown(save_path=str(out_dir / path.stem))
            md = res.markdown.get("markdown_texts", "") if getattr(res, "markdown", None) else ""
            blocks = res.json["res"].get("parsing_res_list", []) if hasattr(res, "json") else []
            labels = [getattr(b, "label", None) or (b.get("label") if isinstance(b, dict) else None) for b in blocks]
            labels = [x for x in labels if x]
            results.append(
                {
                    "source": str(path),
                    "page": None,
                    "mode": "doc",
                    "markdown": md,
                    "blocks": len(blocks),
                    "labels": labels,
                    "out_dir": str(out_dir / path.stem),
                    "figure_only": bool(labels) and all(l in ("image", "figure") for l in labels),
                }
            )
    return results


# ---------------------------------------------------------------- 输出
def render(results: list[dict], args: argparse.Namespace) -> str:
    buf: list[str] = []
    for r in results:
        head = f"# {Path(r['source']).name}"
        if r.get("page") is not None:
            head += f" p{r['page']}"
        if r["mode"] == "text":
            buf.append(f"{head}  boxes={r['n_boxes']} rows={len(r['rows'])}")
            if args.raw:
                flat = [b for row in r["rows"] for b in row]
                for b in sorted(flat, key=lambda d: (d["y"], d["x"])):
                    flag = " *fixed" if b["corrected"] else ""
                    buf.append(f"  y={b['y']:>5} x={b['x']:>5} s={b['score']:.2f}  {b['text']}{flag}")
                    if b["corrected"]:
                        buf.append(f"       raw: {b['raw']}")
            elif args.md:
                for row in r["rows"]:
                    buf.append(" ".join(b["text"] for b in row))
                    buf.append("")
            else:
                for row in r["rows"]:
                    top = min(b["y"] for b in row)
                    cells = " | ".join(b["text"] for b in row)
                    buf.append(f"  y={top:>5}  {cells}")
                    if args.show_fixes:
                        fixed = " ".join(b["text"] for b in row if b["corrected"])
                        if fixed:
                            buf.append(f"          (已纠正: {fixed})")
        else:
            buf.append(f"{head}  mode={r['mode']} blocks={r['blocks']}")
            md = (r.get("markdown") or "").strip()
            plain = re.sub(r"<[^>]+>", "", md).strip() if md else ""
            if not md or len(plain) < 10:
                buf.append("  !! 版面分析没有产出可用文本（整页被判成图 / 空白页）。")
                buf.append("     这类拓扑图 / 截图请改用 --mode text。")
            else:
                buf.append("")
                buf.append(md)
                if r.get("out_dir"):
                    buf.append("")
                    buf.append(f"[markdown + 切图已保存] {r['out_dir']}")
    return "\n".join(buf)
