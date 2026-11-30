# ocrkit

本地 OCR + 视觉模型双通道读图。图片、截图、扫描件、PDF → 文本 / 表格 / 坐标 / 结构。

**默认全程本地推理**：不联网、不上传图片、不消耗 API 额度。需要"看懂关系"（拓扑连线、UI 结构、图表趋势）时才调视觉模型，可以指向局域网自建端点，也可以切云端。

```
ocrkit      # 取字：PP-OCRv6 / PP-StructureV3，给文本 + 坐标 + 表格
ocrkit-look # 看懂：视觉模型读图，可用本地 OCR 结果压住编造
```

---

## 它解决什么问题

单纯取字和"看懂一张图"是两件不同的事，混在一起做会两头不讨好：

| | 本地 OCR | 视觉模型（VLM） |
|---|---|---|
| 逐字符准确度 | 高，不会编造 IP / 编号 / 金额 | 小字会看错、会凭常识补全 |
| 关系与语义 | 完全不懂，只给「字 + 坐标」 | 懂，能说清谁连谁、UI 元素干什么用 |
| 成本 | 零 | 本地零成本 / 云端按 token 计费 |
| 速度 | 20 秒/张（8 线程 CPU） | 本地 3B 约 3–20 秒 |

所以本项目把两者做成**两条独立通道**，需要时再组合：`ocrkit` 只取字，`ocrkit-look` 负责理解，并可以把 OCR 结果一起喂给模型，在系统提示里明确"文字以 OCR 为准"。

---

## 安装

### 方式一：完整运行时（推荐，本地 OCR + VLM）

```bash
git clone https://github.com/st1341815/ocrkit.git
cd ocrkit
bash scripts/install.sh
```

`install.sh` 会做三件事：

1. 在 `~/.local/share/ocrkit/venv` 建一个**隔离 venv**（不动系统 Python）
2. 装 `paddlepaddle` / `paddleocr` / `paddlex[ocr]`（约 1.4GB）
3. 预热模型（PP-OCRv6 约 300MB，从百度 BOS 源下载，国内直连）

装完自检：

```bash
bash scripts/doctor.sh
```

自定义安装位置：`OCRKIT_HOME=/your/path bash scripts/install.sh`

### 方式二：只用视觉模型通道

不需要 paddle 全家桶时，装进自己的环境即可：

```bash
pip install "ocrkit[vlm]"   # requests + Pillow + pypdfium2，约 20MB
```

`ocrkit-look` 会直接在你当前的 Python 里跑，不再 re-exec 到受管 venv。

### 方式三：作为 Agent Skill 使用

`skill/SKILL.md` 是给 LLM Agent 用的调用说明（含边界、参数选择、踩坑提醒）。
把它连同本仓库放到 Agent 的 skill 目录下，或直接让 Agent 读这份文件。

---

## 快速开始

```bash
# 取字（默认 text 模式，输出按行聚类，带 y 坐标）
ocrkit screenshot.png

# 导出结构化 JSON：boxes[] / rows[] / 图片尺寸
ocrkit screenshot.png --json out.json

# 扫描件、发票、报表 → Markdown（含表格和阅读顺序）
ocrkit invoice.pdf --mode doc --out-dir ./out

# 小字、淡图：放大 3 倍 + 降低检测阈值
ocrkit tiny.png --scale 3 --det-box-thresh 0.4

# 批量
ocrkit ./shots/*.png --json all.json
```

`text` 模式输出长这样：

```
# shot.png  boxes=47 rows=34
  y=   64  主路由：10.0.0.1
  y=  135  网络设备 | 旁路由：10.0.0.2 | VMID100
```

- 同一 `y` 行内的多段文字用 `|` 分隔 —— 它们在**同一水平线**上，中间可能有大间距（分列排版）
- `y` 是文本框上沿像素坐标，行列关系可以据此还原
- 行尾 `?` 表示置信度低，别直接信，放大重跑或人工核对

### 看懂关系（视觉模型）

```bash
# 默认 provider=local，需先配 LOCAL_VLM_URL / LOCAL_VLM_MODEL
ocrkit-look 拓扑图.png --ask "列出设备名和 IP，说明各设备怎么连的"

# 先看会发什么、不花钱
ocrkit-look 图.png --ask "..." --dry-run

# 本地模型啃不动的（密集中文小字 / 手写 / 复杂表格）→ 云端
export ZHIPU_API_KEY=...
ocrkit-look 图.png --provider zhipu --ask "..."

# 纯视觉，不跑本地 OCR（快，但小字容易读错）
ocrkit-look 图.png --no-ocr --ask "..."
```

---

## 配置

所有配置都走环境变量，**不内置任何具体地址**。也可以写进 `~/.config/ocrkit/env`（`KEY=VALUE` 格式，不覆盖已有环境变量）。

| 变量 | 默认 | 说明 |
|---|---|---|
| `OCRKIT_HOME` | `~/.local/share/ocrkit` | 运行时根目录（venv / 模型缓存 / 临时文件） |
| `OCRKIT_CONFIG_ENV` | `~/.config/ocrkit/env` | 额外的 KEY=VALUE 配置文件 |
| `OCRKIT_THREADS` | `8` | CPU 线程数 |
| `OCRKIT_MODEL_SOURCE` | `BOS` | PaddleX 模型源；海外可设 `HUGGINGFACE` |
| `OCRKIT_PY` | 自动探测 | 建 venv 用的解释器 |
| `LOCAL_VLM_URL` | 空 | 局域网 OpenAI 兼容端点，如 `http://192.168.1.10:8000/v1/chat/completions` |
| `LOCAL_VLM_MODEL` | 空 | 局域网模型名 |
| `LOCAL_VLM_API_KEY` | `omlx` | 局域网端点 key（多数本地服务只是占位符） |
| `ZHIPU_API_KEY` | 空 | 智谱（GLM-4.6V-Flash 免费档） |
| `DASHSCOPE_API_KEY` | 空 | 阿里百炼 |
| `MOONSHOT_API_KEY` | 空 | Moonshot |

`local` provider 刻意**没有默认地址** —— 复用者的网络里不会有同一台机器。没配就明确报错并给出配置命令，不猜、不静默降级。

---

## 命令参考

### `ocrkit`

| 参数 | 说明 |
|---|---|
| `--mode text\|doc` | `text`=PP-OCRv6 检测+识别（快，默认）；`doc`=PP-StructureV3（版面+表格，慢约 10 倍） |
| `--raw` | 逐框输出，不做行聚类 |
| `--md` | text 模式输出 Markdown 段落 |
| `--json PATH` | 导出完整结构化 JSON |
| `--out-dir DIR` | doc 模式输出目录（markdown + 切图） |
| `--scale N` | 强制放大倍数（1=不放大） |
| `--det-box-thresh F` | 文本框检测阈值，默认 0.6；淡图/小字降到 0.4 |
| `--min-score F` | 置信度下限，低于该值的文本会被引擎丢弃 |
| `--threads N` | CPU 线程，默认 8 |
| `--lang` | 识别语言，默认 `ch`（中英混排） |
| `--pdf-page N` | 只处理 PDF 某一页（0 起） |
| `--orientation` | 方向分类（慢，方向乱的扫描件再加） |
| `--formula` / `--seal` / `--no-table` | doc 模式的公式 / 印章 / 表格开关 |

### `ocrkit-look`

| 参数 | 说明 |
|---|---|
| `--ask TEXT` | 要问什么（自然语言，**越具体越准**） |
| `--provider` | `local`（默认）/ `zhipu` / `dashscope` / `moonshot` |
| `--with-ocr` / `--no-ocr` | 是否先跑本地 OCR 再注入；留空按 provider 决定 |
| `--base-url` / `--model` / `--api-key` | 覆盖 provider 配置 |
| `--max-side N` | 图片长边上限（local 1536 / 云端 2048） |
| `--retry N` | 重试轮数（云端拥堵时加大） |
| `--dry-run` | 只构造请求不发送，零费用 |

---

## 已知限制

这些不是 bug，是当前方案的边界，先知道能省很多时间：

1. **`doc` 模式对截图/拓扑图无效** —— PP-StructureV3 的版面分析会把整页判成 figure，输出只有一个 `<img>`。这类图必须用 `text`。
2. **本机 CPU 跑不动视觉语言模型** —— 试过 PaddleOCR-VL 0.9B：拓扑图整页判成 figure，强制 OCR 后 10 分钟不收敛。取字用 `text`，要理解就借局域网 GPU 或云端，别在 CPU 上硬扛。
3. **小模型会编造关系** —— 3B 级别模型抄字很准，但被问"层级/关系"时会按分类名硬凑。提问要具体，别问"这张图在讲什么"。
4. **本地服务会崩** —— 连续处理几张大图后进程可能因内存累积退出（`Connection refused`，主机仍在）。用 launchd `KeepAlive` / systemd `Restart=` 守护。
5. **速度**：text 模式约 20 秒/张（含模型加载，8 线程）；doc 模式约 100 秒/张。

更多细节见 [`docs/troubleshooting.md`](docs/troubleshooting.md)。

---

## 设计说明

- **隔离 venv**：PaddleOCR 的依赖链（paddlepaddle / paddlex / numpy / opencv）版本咬得死，装进系统 Python 容易和宿主机打架。所以重依赖全在 `OCRKIT_HOME/venv` 里，脚本启动时自动 re-exec 过去。
- **零依赖主包**：`pip install ocrkit` 只装一个几十 KB 的壳，重依赖按需安装。
- **PYTHONPATH 免疫**：宿主环境（IDE、conda、某些平台）往 `PYTHONPATH` 塞 site-packages 会让 venv 里的 numpy 被顶掉。re-exec 前统一清空。

原理与取舍见 [`docs/architecture.md`](docs/architecture.md)。

---

## 目录结构

```
ocrkit/
├── src/ocrkit/
│   ├── config.py        # 集中配置，全部走环境变量 + XDG 默认值
│   ├── runtime.py       # 受管 venv 引导 / re-exec / PYTHONPATH 清理
│   ├── layout.py        # 行聚类 + 数字上下文形近字修正
│   ├── engine_ocr.py    # PP-OCRv6 / PP-StructureV3
│   ├── engine_vlm.py    # provider 表 / 请求构造 / 退化检测
│   ├── cli_ocr.py       # ocrkit 命令
│   └── cli_vlook.py     # ocrkit-look 命令
├── scripts/
│   ├── install.sh       # 建 venv + 装依赖 + 预热模型
│   └── doctor.sh        # 环境自检
├── skill/SKILL.md       # 给 Agent 用的调用说明
├── docs/                # 架构 / 排障 / provider 配置
└── tests/
```

---

## License

MIT
