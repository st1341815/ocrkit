"""``ocrkit-look`` 命令行入口：视觉模型读图。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import config, runtime
from . import engine_vlm as vlm


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ocrkit-look",
        description="视觉模型读图（OpenAI 兼容端点）。默认走局域网模型，图片不出内网。",
        epilog="配置：设置 LOCAL_VLM_URL / LOCAL_VLM_MODEL 指向你的本地服务，"
               "或 --provider zhipu 用云端。先加 --dry-run 看会发什么。",
    )
    ap.add_argument("inputs", nargs="+", help="图片或 PDF 路径")
    ap.add_argument("--ask", default=vlm.DEFAULT_ASK, help="要问什么（自然语言）")
    ap.add_argument("--provider", default="local", choices=list(vlm.providers()),
                    help="local=局域网模型（默认）；zhipu/dashscope/moonshot=云端")
    ap.add_argument("--with-ocr", dest="with_ocr", action="store_true", default=None,
                    help="先跑本地 OCR，把文字+坐标喂给模型；留空按 provider 决定")
    ap.add_argument("--no-ocr", dest="with_ocr", action="store_false",
                    help="跳过本地 OCR，纯视觉分析")
    ap.add_argument("--model", default="", help="模型名，留空用 provider 默认")
    ap.add_argument("--api-key", default="", help="直接给 key，留空则读环境变量")
    ap.add_argument("--base-url", default="", help="自定义 OpenAI 兼容 endpoint")
    ap.add_argument("--max-side", type=int, default=None,
                    help="图片长边上限；留空用 provider 默认（local 1536 / 云端 2048）")
    ap.add_argument("--pdf-page", type=int, default=None, help="PDF 取第几页（0 起）")
    ap.add_argument("--timeout", type=int, default=None, help="请求超时秒数；留空用 provider 默认")
    ap.add_argument("--retry", type=int, default=None, help="最多重试轮数，留空用 provider 默认退避")
    ap.add_argument("--max-tokens", type=int, default=None, help="输出上限；留空用 provider 默认")
    ap.add_argument("--json", dest="json_out", default="", help="完整响应写入该 JSON 文件")
    ap.add_argument("--dry-run", action="store_true", help="只构造请求不发送（不花钱，查配置）")
    return ap


def _resolve_local(cfg: dict) -> tuple[str, str]:
    """local provider 缺配置时，给出能直接照抄的修复命令。"""
    url = cfg["url"]
    model = cfg["model"]
    missing = []
    if not url:
        missing.append("LOCAL_VLM_URL")
    if not model:
        missing.append("LOCAL_VLM_MODEL")
    if missing:
        sys.exit(
            f"local provider 缺少配置：{' / '.join(missing)}\n\n"
            f"本项目不内置任何局域网地址——复用者的网络里不会有同一台机器。\n"
            f"配置方式（任选其一）：\n"
            f"  1) 环境变量：\n"
            f"       export LOCAL_VLM_URL=http://192.168.1.10:8000/v1/chat/completions\n"
            f"       export LOCAL_VLM_MODEL=<你的模型名>\n"
            f"  2) 配置文件 {config.config_env_file()}：\n"
            f"       LOCAL_VLM_URL=http://192.168.1.10:8000/v1/chat/completions\n"
            f"       LOCAL_VLM_MODEL=<你的模型名>\n"
            f"  3) 临时指定：--base-url http://... --model ...\n\n"
            f"没有本地模型？直接用云端：--provider zhipu（需 ZHIPU_API_KEY）"
        )
    return url, model


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)

    config.load_env_file()
    # 只做视觉模型读图时不需要 paddle，但 Pillow / requests 是硬需求
    runtime.reexec_into_venv("ocrkit.cli_vlook", require=["requests", "PIL"])

    table = vlm.providers()
    prov = table[args.provider]

    if args.with_ocr is None:
        args.with_ocr = bool(prov.get("ocr_inject", True))

    url = args.base_url or prov["url"]
    model = args.model or prov["model"]
    if args.provider == "local" and not args.base_url:
        url, model = _resolve_local(prov)

    key = args.api_key or os.environ.get(prov["key_env"], "") or prov.get("key_default", "")
    max_side = args.max_side or prov.get("max_side", 2048)
    timeout = args.timeout or prov.get("timeout", 180)
    max_tokens = args.max_tokens or prov.get("max_tokens", 8192)
    waits = list(prov.get("retry_wait") or vlm.RETRY_WAIT)
    if args.retry is not None:
        if args.retry <= 0:
            waits = []
        else:
            # 允许 --retry 超过内置轮数：按最后一档时长继续排队
            while len(waits) < args.retry:
                waits.append(waits[-1] if waits else 120)
            waits = waits[:args.retry]

    if not key and not args.dry_run:
        sys.exit(
            f"缺少 API key：设置环境变量 {prov['key_env']}，或加 --api-key。\n"
            f"也可以写进 {config.config_env_file()}"
        )

    # 本地端点先探活：不通就立刻报，别让用户干等 600s 超时
    if args.provider == "local" and not args.dry_run:
        err, available = vlm.probe(url, key)
        if err:
            root = url.split("/v1/")[0].rstrip("/")
            if vlm.is_connection_refused(err):
                sys.exit(
                    f"本地视觉模型服务没有响应 —— 进程很可能已经退出。\n"
                    f"  端点：{root}\n"
                    f"  原因：{err}\n\n"
                    f"这不是网络问题（主机通常还在线），是模型服务进程挂了。\n"
                    f"小模型连续处理几张大图后容易因内存累积被系统回收。\n\n"
                    f"恢复：重启服务（launchd kickstart / systemctl restart），"
                    f"再用 curl -H 'Authorization: Bearer <key>' {root}/v1/models 验证。\n"
                    f"当前急用：--provider zhipu（图片会出内网）"
                )
            sys.exit(
                f"本地视觉模型端点异常：{root}\n  原因：{err}\n\n"
                f"排查顺序：\n"
                f"  1) key 不对会返 401：用 LOCAL_VLM_API_KEY 覆盖\n"
                f"  2) 地址变了就设 LOCAL_VLM_URL，或加 --base-url 指定\n"
                f"  3) 云端兜底：--provider zhipu"
            )
        if available and model not in available:
            sys.exit(
                f"端点活着，但没有模型 {model}。\n"
                f"  可用模型：{', '.join(available)}\n"
                f"  用 --model 指定，或设 LOCAL_VLM_MODEL 环境变量。"
            )

    paths: list[Path] = []
    for item in args.inputs:
        p = Path(item).expanduser()
        if not p.exists():
            sys.exit(f"输入不存在: {item}")
        paths.append(p)

    # ---- 本地 OCR 通道
    ocr_text = ""
    if args.with_ocr:
        sys.stderr.write("[1/2] 本地 OCR 取字…\n")
        ocr_text = vlm.local_ocr_text(paths, args.pdf_page)
        sys.stderr.write(f"      拿到 {len(ocr_text.splitlines())} 行\n")

    # ---- 图像通道
    sys.stderr.write("[2/2] 构造多模态请求…\n")
    parts: list[dict] = []
    img_parts: list[dict] = []
    notes: list[str] = []
    total_bytes = 0
    for p in paths:
        data_url, size, note, nbytes = vlm.load_image(p, max_side, args.pdf_page)
        total_bytes += nbytes
        notes.append(f"{p.name} {size[0]}x{size[1]} {nbytes // 1024}KB {note}".strip())
        seg = {"type": "image_url", "image_url": {"url": data_url}}
        parts.append(seg)
        img_parts.append(seg)

    user_text = f"任务：{args.ask}\n"
    if ocr_text:
        user_text += (
            f"\n以下是我用本地 OCR 逐字符识别出的全部文字（含 y 坐标，从上往下递增）：\n"
            f"```\n{ocr_text}\n```\n"
            f"\n请以此文字为准，补上它给不了的关系与结构。"
        )
    parts.append({"type": "text", "text": user_text})

    payload = {
        "model": model,
        "messages": [
            {"role": "system",
             "content": (vlm.SYSTEM_PROMPT if ocr_text else vlm.SYSTEM_PROMPT_VISUAL)
                        + prov.get("prompt_suffix", "")},
            {"role": "user", "content": parts},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }

    sys.stderr.write(
        f"      provider={args.provider} model={model} "
        f"images={len(paths)} 约 {total_bytes // 1024}KB"
        + ("（已缩放）" if any("缩放" in n for n in notes) else "") + "\n"
    )

    if args.dry_run:
        preview = json.loads(json.dumps(payload))
        for seg in preview["messages"][1]["content"]:
            if seg["type"] == "image_url":
                seg["image_url"]["url"] = seg["image_url"]["url"][:60] + f"...({len(seg['image_url']['url'])} chars)"
        preview["messages"][1]["content"][-1]["text"] = user_text[:600] + ("…" if len(user_text) > 600 else "")
        print(f"[dry-run] POST {url}")
        print(json.dumps(preview, ensure_ascii=False, indent=2))
        print("\n[dry-run] 未发送请求，零费用。")
        return

    sys.stderr.write("     请求中…\n")
    encodings = vlm.LOCAL_RETRY_ENCODINGS if args.provider == "local" else [None]
    data = None
    for enc_idx, enc in enumerate(encodings):
        if enc_idx:
            q, opt = enc
            sys.stderr.write(f"     ↻ 重试 {enc_idx}：图片改用 JPEG quality={q} optimize={opt}\n")
            for p, seg in zip(paths, img_parts):
                d_url, _sz, _nt, _nb = vlm.load_image(p, max_side, args.pdf_page,
                                                      quality=q, optimize=opt)
                seg["image_url"]["url"] = d_url
        data = vlm.post(url, key, payload, timeout, waits, args.provider)
        reason = vlm.degenerate_reason(vlm.extract_text(data), data.get("usage") or {}, max_tokens)
        if not reason:
            break
        sys.stderr.write(f"     ⚠ 输出退化（{reason}）\n")
        if enc_idx == len(encodings) - 1:
            sys.stderr.write("     已换编码仍未恢复，建议改用 --provider zhipu\n")
            break

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    usage = (data or {}).get("usage") or {}
    print(vlm.extract_text(data or {}))
    if usage:
        sys.stderr.write(
            f"\n[usage] prompt={usage.get('prompt_tokens', '?')} "
            f"completion={usage.get('completion_tokens', '?')} "
            f"total={usage.get('total_tokens', '?')}\n"
        )


if __name__ == "__main__":
    main()
