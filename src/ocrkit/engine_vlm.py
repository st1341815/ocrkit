"""视觉模型通道：把「本地 OCR 取字」和「VLM 理解关系」拼成一条流水线。

核心设计
--------
OCR 给的是**字和坐标**，字准但不懂关系；VLM 懂关系但读小字会编造。
两条通道合起来才准：把 OCR 的文本一起喂给 VLM，并明确「文字以 OCR 为准，
你只管关系」。纯 VLM 读密集小字会瞎编，单 OCR 又看不懂结构。

provider 之间的差异不只是 URL：超时、max_tokens、图片长边、重试退避、
是否注入 OCR 文本，全都不同。所以每个 provider 自带一套默认参数，
在 ``providers()`` 里集中维护。
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import sys
from pathlib import Path

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".gif"}
PDF_EXT = {".pdf"}

RETRY_CODES = {429, 500, 502, 503, 504}

# 智谱免费视觉模型全网挤爆，429/code 1305 是常态而非异常。
# 读图是低频操作，宁可多等几分钟也要拿到结果，所以默认退避拉长到约 8 分钟。
RETRY_WAIT = [5, 10, 20, 40, 60, 90, 120, 180]

# 本地小模型（MLX 4bit 量化的 3B 级）在个别图片上会陷入重复循环，输出整屏
# 同一个字符刷满 max_tokens。实测换 JPEG 编码参数即可恢复，故按顺序备几组重试；
# 云端模型不需要。参数是 (quality, optimize)。
LOCAL_RETRY_ENCODINGS = [(88, True), (90, False), (92, True)]
DEGEN_CHAR_RATIO = 0.28
DEGEN_RUN_LEN = 40

SYSTEM_PROMPT = """你是视觉理解专家。用户给你一张图和它的本地 OCR 文本。

规则，必须遵守：
1. 图中所有文字（IP、编号、型号、金额、人员、时间）一律以本地 OCR 结果为准。OCR 是逐字符机器识别，不会编造；你自己的目视读取可能看错。若两者冲突，信 OCR。
2. OCR 只提供「字 + 坐标」，不提供关系。你的核心价值是补上 OCR 给不了的部分：谁连谁、层级归属、分组边界、数据流向、UI 元素的用途和操作路径。
3. 不确定就明确说「不确定」。宁可留空，不要猜。
4. 输出中文，结构化（小标题 + 表格 / 列表），能直接拿给人看，不要写成一段流水话。
5. 不要复述 OCR 全文。只在引用关键文字时点名，其余用它的结论。"""

# 纯视觉通道用的系统提示。本地小模型不注入 OCR 文本时走这套，
# 避免提示词里「以 OCR 为准」的指令在没有 OCR 文本时误导模型。
SYSTEM_PROMPT_VISUAL = """你是视觉理解专家。用户给你一张图（可能多张），请直接读图作答。

规则，必须遵守：
1. 逐字读取图中的所有文字（IP、编号、型号、金额、人员、时间）。没看清的字就写「？」，
   不要凭常识补全、不要改写格式。
2. 重点讲清关系：谁连谁、层级归属、分组边界、数据流向、UI 元素的用途和操作路径。
3. 不确定就明确说「不确定」。宁可留空，不要猜。
4. 输出中文，结构化（小标题 + 表格 / 列表），能直接拿给人看，不要写成一段流水话。
5. 不要漏行。表格类内容按行列完整还原。"""

DEFAULT_ASK = "这张图在讲什么？把结构、元素之间的关系、以及你能推断出的业务含义讲清楚。"


def providers() -> dict[str, dict]:
    """provider 参数表。每次调用都重新读环境变量，保证 --env 文件先生效。"""
    return {
        "local": {
            # 刻意不给默认地址：复用者的局域网里不会有同一台机器。
            # 没配就直接报错，比连一个不存在的 IP 干等 600 秒强。
            "url": os.environ.get("LOCAL_VLM_URL", ""),
            "key_env": "LOCAL_VLM_API_KEY",
            "key_default": "omlx",
            "model": os.environ.get("LOCAL_VLM_MODEL", ""),
            "timeout": 600,
            "max_tokens": 1500,
            "max_side": 1536,
            # 本地服务不会 429；真挂了（主机睡眠 / 进程退出）几秒内也不会自愈，
            # 所以只做短促的 3 次重试，快速失败好过傻等 8 分钟。
            "retry_wait": [3, 8, 20],
            # 小模型的通病：读字很准，但被问「层级/关系」时会按分类名的字典序
            # 硬凑连线。教训是别写长篇纪律——3B 的注意力扛不住，会把输出格式
            # 一起搞崩。一句话点到即止，实测最有效。
            "prompt_suffix": "\n看不清连线就写「无法辨认连接关系」，不要按分类顺序编层级。",
            # 实测（36 次请求，每组合 3 次采样）：3B 模型「纯视觉」反而更准。
            # UI 截图纯视觉 100%，注入 OCR 后 0-100% 波动；且注入前要多跑一次
            # 本地 OCR（7-26s）。故 local 默认不注入。
            "ocr_inject": False,
        },
        "zhipu": {
            "url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
            "key_env": "ZHIPU_API_KEY",
            "model": "glm-4.6v-flash",
            "timeout": 180,
            "max_tokens": 8192,
            "max_side": 2048,
            "retry_wait": [5, 10, 20, 40, 60, 90, 120, 180],
        },
        "dashscope": {
            "url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
            "key_env": "DASHSCOPE_API_KEY",
            "model": "qwen3.7-plus",
            "timeout": 180,
            "max_tokens": 4096,
            "max_side": 2048,
            "retry_wait": [5, 10, 20, 40],
        },
        "moonshot": {
            "url": "https://api.moonshot.cn/v1/chat/completions",
            "key_env": "MOONSHOT_API_KEY",
            "model": "kimi-latest",
            "timeout": 180,
            "max_tokens": 4096,
            "max_side": 2048,
            "retry_wait": [5, 10, 20, 40],
        },
    }


# ---------------------------------------------------------------- 图片
def load_image(path: Path, max_side: int, pdf_page: int | None,
               quality: int = 88, optimize: bool = True):
    """返回 (data_url, (w,h), note, nbytes)。PDF 取指定页。

    quality/optimize 是为了绕开本地小模型的重复退化：实测同一张图换 JPEG
    编码参数即可让模型从「整屏感叹号」恢复正常，故允许重试时换参数。
    """
    from PIL import Image

    note = ""
    if path.suffix.lower() in PDF_EXT:
        from pypdfium2 import PdfDocument

        pdf = PdfDocument(str(path))
        idx = 0 if pdf_page is None else pdf_page
        if idx >= len(pdf):
            raise SystemExit(f"PDF 只有 {len(pdf)} 页，--pdf-page {idx} 越界")
        page = pdf[idx]
        w_pt, h_pt = page.get_size()
        scale = 2000 / max(w_pt, h_pt) if max(w_pt, h_pt) < 2000 else 2.0
        img = page.render(scale=scale).to_pil()
        note = f"（PDF 第 {idx + 1}/{len(pdf)} 页）"
    else:
        img = Image.open(path)

    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    if img.mode == "L":
        img = img.convert("RGB")

    w, h = img.size
    if max(w, h) > max_side:
        ratio = max_side / max(w, h)
        img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
        note += f"（原图 {w}x{h} 已缩放到 {img.size[0]}x{img.size[1]}）"

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=optimize)
    b64 = base64.b64encode(buf.getvalue()).decode()
    return f"data:image/jpeg;base64,{b64}", img.size, note, len(buf.getvalue())


def local_ocr_text(paths: list[Path], pdf_page: int | None) -> str:
    """调 ``ocrkit`` text 模式拿回「字 + 坐标」。失败返回空串，不阻断流程。"""
    import subprocess

    from . import runtime

    cmd = [sys.executable, "-m", "ocrkit.cli_ocr", *[str(p) for p in paths]]
    if pdf_page is not None:
        cmd += ["--pdf-page", str(pdf_page)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600,
                           env=runtime.subprocess_env())
        out = (r.stdout or "").strip()
        if r.returncode != 0 or not out:
            sys.stderr.write(f"[warn] 本地 OCR 未产出结果，仅用图像分析：{(r.stderr or '')[-300:]}\n")
            return ""
        kept = [ln for ln in out.splitlines()
                if ln.strip() and not ln.startswith(("### [", "# "))]
        return "\n".join(kept)
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"[warn] 本地 OCR 调用失败（{exc}），仅用图像分析\n")
        return ""


# ---------------------------------------------------------------- 端点探测
def probe(base_url: str, key: str = "", timeout: float = 5.0) -> tuple[str, list[str]]:
    """探测 OpenAI 兼容端点是否活着，返回 (错误描述, 可用模型 id 列表)。

    错误描述为空串表示正常。注意必须带上 key：本地服务（omlx / LM Studio /
    vLLM）对 /v1/models 同样校验鉴权，不带 key 会得到一个 401，
    很容易被误判成「服务没开」。
    """
    import requests

    root = base_url.split("/v1/")[0].rstrip("/")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        r = requests.get(f"{root}/v1/models", headers=headers, timeout=timeout)
        if r.status_code == 200:
            try:
                ids = [m.get("id", "") for m in r.json().get("data", []) if m.get("id")]
            except Exception:  # noqa: BLE001
                ids = []
            return "", ids
        if r.status_code in (401, 403):
            return f"HTTP {r.status_code} —— 端点活着，但鉴权没通过（key 不对）", []
        return f"HTTP {r.status_code}", []
    except Exception as exc:  # noqa: BLE001
        return str(exc)[:200], []


def is_connection_refused(err: str) -> bool:
    low = (err or "").lower()
    return "refused" in low or "connectionerror" in low or "connection" in low


# ---------------------------------------------------------------- 请求
def post(url: str, key: str, payload: dict, timeout: int,
         waits: list[int] | None = None, provider: str = "") -> dict:
    import time

    import requests

    waits = RETRY_WAIT if waits is None else waits
    last = ""
    for attempt in range(len(waits) + 1):
        try:
            resp = requests.post(
                url,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=payload,
                timeout=timeout,
            )
        except requests.exceptions.RequestException as exc:
            last = f"{type(exc).__name__}: {exc}"
            if attempt < len(waits):
                wait = waits[attempt]
                sys.stderr.write(f"     请求失败，{wait}s 后重试 ({attempt + 1}/{len(waits)})…\n")
                time.sleep(wait)
                continue
            break

        if resp.status_code == 200:
            return resp.json()
        last = f"HTTP {resp.status_code}\n{resp.text[:600]}"
        retriable = resp.status_code in RETRY_CODES or "1305" in resp.text[:200]
        # 余额不足 / key 无效这类错误重试没有意义，直接退出
        if not retriable:
            break
        if attempt < len(waits):
            wait = waits[attempt]
            sys.stderr.write(
                f"     排队中（HTTP {resp.status_code}），{wait}s 后重试 "
                f"({attempt + 1}/{len(waits)})…\n"
            )
            time.sleep(wait)
            continue
        break

    if provider == "local":
        root = url.split("/v1/")[0].rstrip("/")
        if is_connection_refused(last):
            sys.exit(
                f"本地视觉模型服务没有响应 —— 进程很可能已经退出。\n"
                f"  端点：{root}\n"
                f"  底层报错：{last[:200]}\n\n"
                f"这不是网络问题（主机通常还在线），是模型服务进程挂了。\n"
                f"小模型连续处理几张大图后容易因内存累积被系统回收。\n\n"
                f"恢复：\n"
                f"  · 配了 launchd / systemd 守护：kickstart 或 systemctl restart 对应服务\n"
                f"  · 没配守护：手动重启服务\n"
                f"  · 验证恢复：curl -H 'Authorization: Bearer <key>' {root}/v1/models\n\n"
                f"当前急用：--provider zhipu（图片会出内网）"
            )
        sys.exit(
            f"本地视觉模型调用失败：{last}\n\n"
            f"排查顺序：\n"
            f"  1) 鉴权：端点需要 Bearer key，可用 LOCAL_VLM_API_KEY 指定\n"
            f"  2) 模型名：改 --model，或设 LOCAL_VLM_MODEL 环境变量\n"
            f"  3) 浏览器打开 {root}/v1/models 看返回什么\n"
            f"  4) 实在不行用云端兜底：--provider zhipu"
        )

    sys.exit(
        f"API 出错 {last}\n\n"
        "排查顺序：\n"
        "  1) 429 / code 1305 = 免费模型排队。等几分钟重跑，或加 --retry 15 让它多等。\n"
        "  2) 1113 余额不足 = 该模型要付费，换免费型号或充值。\n"
        "  3) 401 = key 本身无效，去服务商控制台重新生成。\n"
        "  4) 404 = 模型名写错，核对服务商文档。"
    )


# ---------------------------------------------------------------- 退化检测
def degenerate_reason(text: str, usage: dict, max_tokens: int) -> str:
    """检测小模型的重复退化。返回原因字符串；正常返回空串。

    实测两种形态：①整屏同一个字符刷满上限；②短句交替循环（同一句话反复
    几十遍）。后者字符占比不高，必须按句子去重才能识别。
    """
    s = (text or "").strip()
    if not s:
        return "输出为空"
    from collections import Counter

    top_ch, top_cnt = Counter(s).most_common(1)[0]
    if len(s) >= 40 and top_cnt / len(s) > DEGEN_CHAR_RATIO:
        return f"单字符 {top_ch!r} 占 {top_cnt / len(s):.0%}"

    run = best = 1
    for i in range(1, len(s)):
        run = run + 1 if s[i] == s[i - 1] else 1
        if run > best:
            best = run
    if best >= DEGEN_RUN_LEN:
        return f"连续重复 {best} 个字符"

    segs = [x.strip() for x in re.split(r"[。\n！？!?；;]+", s) if x.strip()]
    if len(segs) >= 6 and len(set(segs)) / len(segs) < 0.5:
        return f"句子循环（{len(segs)} 句仅 {len(set(segs))} 种）"

    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    if len(lines) >= 6 and len(set(lines)) / len(lines) < 0.5:
        return f"行循环（{len(lines)} 行仅 {len(set(lines))} 种）"

    ct = (usage or {}).get("completion_tokens") or 0
    if max_tokens and ct >= max_tokens and top_cnt / len(s) > 0.15:
        return f"撞满 max_tokens={max_tokens} 且字符高度重复"
    return ""


def extract_text(data: dict) -> str:
    try:
        msg = data["choices"][0].get("message", {})
        content = msg.get("content", "")
        if isinstance(content, list):  # 部分实现返回分段
            content = "".join(
                seg.get("text", "") if isinstance(seg, dict) else str(seg) for seg in content
            )
        reasoning = msg.get("reasoning_content") or ""
        text = (content or "").strip()
        if not text and reasoning:
            text = reasoning.strip()
        if not text:
            return "(模型未返回文本，原始响应已存到 --json 输出)"
        return text
    except Exception:  # noqa: BLE001
        return json.dumps(data, ensure_ascii=False, indent=2)[:2000]
