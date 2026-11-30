---
name: ocrkit
description: "本地 OCR 与文档解析（PaddleOCR PP-OCRv6 / PP-StructureV3）。把图片、截图、扫描件、PDF 转成带坐标的文本、Markdown 或表格。用于「读这张图里的字」「提取表格」「解析 PDF 发票/报表」这类任务。纯本地推理，图片不出机器，不消耗 API 额度。需要「看懂」拓扑图/UI 截图的语义关系时，用 ocrkit-look 走视觉模型双通道。"
version: 1.0.0
author: ocrkit contributors
license: MIT
compatibility: linux, macos
metadata:
  ocrkit:
    label:
      zh: "本地 OCR"
      en: "Local OCR"
    summary:
      zh: "图片/PDF → 文字、表格、坐标，纯本地推理。"
      en: "Images/PDF to text, tables and coordinates, fully local."
  harness:
    emoji: "🔍"
    tags: [OCR, PDF, Image, Table, Document]
---

# 本地 OCR（ocrkit）

把图片 / 截图 / 扫描件 / PDF 变成**机器可用的文本和结构**。全部在本机推理，不联网、不调用视觉模型 API。

本文件是给 Agent（LLM）看的调用说明。面向人的安装与配置见仓库 `README.md`。

## 什么时候用

| 场景 | 用哪个模式 |
|---|---|
| 截图、拓扑图、流程图、UI 界面取字 | `ocrkit`（`text`，默认） |
| 扫描件、发票、报表、书籍页、表格 → Markdown | `ocrkit --mode doc` |
| 只要每块文字的位置，自己还原版面 | `ocrkit --raw` |
| PDF | 直接传 `.pdf`，自动转图 |
| 看懂拓扑连线、UI 结构、图表趋势 | `ocrkit-look`（视觉模型） |

**不要**用它做：图像内容理解（这是什么东西、什么牌子、什么情绪）、判断连线/箭头关系、识别手写潦草字。这些是视觉模型的能力，OCR 只能给你字和位置。

## 快速开始

```bash
# 取字
ocrkit 图片.png

# 结构化 JSON
ocrkit 图片.png --json out.json

# 文档/表格
ocrkit scan.pdf --mode doc --out-dir ./doc_out

# 看懂关系（需先配 LOCAL_VLM_URL / LOCAL_VLM_MODEL）
ocrkit-look 拓扑图.png --ask "列出设备名和 IP，说明各设备怎么连的"
```

脚本会自动 re-exec 到受管 venv，**不需要手动激活环境**。

## 参数

### `ocrkit`

| 参数 | 说明 |
|---|---|
| `--mode text\|doc` | `text`=PP-OCRv6 检测+识别（快，默认）；`doc`=PP-StructureV3（版面+表格，慢 10 倍） |
| `--raw` | 逐框输出，不做行聚类 |
| `--md` | 输出 Markdown 段落 |
| `--json PATH` | 导出完整结构化 JSON |
| `--out-dir DIR` | `doc` 模式的输出目录（markdown + 切图） |
| `--scale N` | 强制放大倍数（1=不放大） |
| `--det-box-thresh F` | 文本框阈值，默认 0.6；图淡/字小可降到 0.4 |
| `--min-score F` | 置信度下限 |
| `--threads N` | CPU 线程，默认 8 |
| `--lang` | 识别语言，默认 `ch`（中英混排） |
| `--pdf-page N` | 只处理 PDF 的某一页（0 起） |

### `ocrkit-look`

| 参数 | 说明 |
|---|---|
| `--ask TEXT` | 要问什么（**越具体越准**） |
| `--provider` | `local`（默认）/ `zhipu` / `dashscope` / `moonshot` |
| `--with-ocr` / `--no-ocr` | 是否注入本地 OCR 文本；留空按 provider 决定 |
| `--max-side N` | 图片长边上限（local 1536 / 云端 2048） |
| `--dry-run` | 只构造请求不发送，零费用 |

## 输出怎么读

`text` 模式默认输出：

```
# image: shot.png  1771x2126  boxes=47  rows=34
  y=   64  主路由：10.0.0.1
  y=  135  网络设备 | 旁路由：10.0.0.2 | 虚拟机VMID100
```

- 同一 `y` 行内的多段文字用 `|` 分隔，表示它们在**同一水平线**上，中间可能有很大间距（分列排版）
- `y` 是文本框上沿像素坐标，行列相对关系可以据此还原
- 末尾 `?` 表示该行置信度低（< `--min-score`），**不要直接信任**，应放大重跑或人工核对
- 建议：拿到 `y` 后套一层"左列是分类标签、中间是设备名、右侧是备注"这类假设来分组，比逐条读更准

## 给调用者（LLM）的纪律

1. 先用 `text` 模式拿全部文字和坐标，**再决定**要不要 `doc`。
2. 看不清 / 结果可疑时，优先**放大重跑**（`--scale 2`）而不是换模型。
3. 识别出的数字（IP、编号、金额、型号）**必须交叉核对**：用正则抽取后检查格式，可疑的标出来告知用户，不要静默修正。
4. 图片类文档最终应转成表格维护，图只留给人看。
5. `doc` 模式对截图/拓扑图无效（整页判成 figure，输出只有 `<img>`），遇到空输出立刻换 `text`。
6. 视觉模型抄字会编造，**关键字段以 OCR 结果为准**。

## 已知问题（踩过的坑，改代码前先看）

1. **`PYTHONPATH` 污染**：宿主环境往 `PYTHONPATH` 塞 site-packages 会让 venv 里的 numpy 被顶掉，报 `ModuleNotFoundError: numpy._core`。项目已在 re-exec 前清空，**不要绕过这一点直接裸跑 `venv/bin/python`**。
2. **oneDNN 崩溃**：paddle 3.3.1 + PP-OCRv6 在 MKLDNN 路径上抛 `ConvertPirAttribute2RuntimeAttribute not support`。已固定 `enable_mkldnn=False`，别打开。
3. **模型源**：默认 `PADDLE_PDX_MODEL_SOURCE=BOS`（百度源，国内直连）。海外设 `OCRKIT_MODEL_SOURCE=HUGGINGFACE`。
4. **环境变量必须早于 import**：paddlex 在 import 阶段固化缓存路径，import 后再设无效。
5. **PP-StructureV3 会把整张图判成 figure**：对示意图/拓扑图/截图无效，改用 `text`。
6. **速度**：text 模式 8 线程约 20 秒/张（含模型加载）；doc 模式约 100 秒/张。
7. **首次运行**要下载模型（约 300MB），需要几秒到几分钟，之后走缓存。

排障细节见仓库 `docs/troubleshooting.md`。

## 视觉模型通道的边界

`ocrkit` 只给「字 + 坐标」，不懂关系。要看懂**拓扑图连线、UI 元素用途、图表趋势**，用 `ocrkit-look`。

**核心设计是双通道，不要只用 VLM**：本地 OCR 负责逐字符取字（不会编造 IP/编号），VLM 负责补关系（谁连谁、层级、流向）。两者一起喂，并在系统提示里明确「文字以 OCR 为准」。纯 VLM 读小字会瞎编，单 OCR 又看不懂结构。

注意：**本地 3B 级模型默认不注入 OCR 文本**——实测注入后精度反而下降（长 context 挤占注意力），且要白跑一次 OCR。只有云端 provider 默认注入。

### 3B 级模型的能力边界

| 任务 | 表现 | 怎么用 |
|---|---|---|
| 抄设备名 / IP / 编号 | ✅ 全对 | 放心用 |
| 按类别归组 | ✅ 正确 | 放心用 |
| 说清「谁连谁」的拓扑连线 | ⚠️ 会按分类名字典序硬凑 | **不要采信**，交人看原图 |
| 密集中文小字（< ~12px） | ⚠️ 会漏 | `--max-side 2048` 或换云端 |
| 手写体 | ❌ | 直接上云端 |

三条使用纪律：

1. **提问要具体**：「列出设备名和 IP」可以；「这张图在讲什么」这类抽象问题，小模型最容易开始编。
2. **系统提示要短**：一句话最有效，写长纪律反而把输出格式搞崩，小模型的注意力扛不住。
3. 追求真正的拓扑推理，别在 3B 上耗，直接换 7B 或云端。

### 服务稳定性

本地服务**不是常驻不坏**的。实测连续处理 4 张大图后进程退出，约 6 分钟不自动恢复。

| 现象 | 含义 |
|---|---|
| `Connection refused` + 端口关闭 | **模型进程已退出**，不是网络问题 |
| `curl /v1/models` 返回 000 | 同上 |
| SSH 仍可连 | 主机正常，只是服务进程没了 |

**根治**：用 launchd `KeepAlive`（macOS）或 systemd `Restart=always`（Linux）自动拉起。
**临时对策**：批量前重启一次；每 3–4 张休息几秒；缩小 `--max-side`。

`ocrkit-look` 已内置区分：遇到 `Connection refused` 会直接提示「进程已退出 + 恢复方式」，不会误导你去查网络。

### 边界与隐私

- `--provider local` 图片不出内网；只有 `--provider zhipu/dashscope/moonshot` 才离开本机。
- 敏感图（密码、客户资料、证件）用默认档。
- PDF 直接支持（`--pdf-page N` 取指定页），内部用 pypdfium2 渲染。
- 失败会明确报 HTTP 状态码和排查方向，不会静默降级。
- 单纯取字**不要走视觉通道**，用 `ocrkit` 的 `text` 模式，快 20 倍且零成本。
