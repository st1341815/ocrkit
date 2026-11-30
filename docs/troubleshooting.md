# 排障

按「症状 → 原因 → 处理」组织。这些都是实际踩出来的，不是从文档抄的。

---

## 一、安装与启动

### `ModuleNotFoundError: numpy._core` / venv 里的 numpy 被顶掉

**症状**：re-exec 到受管 venv 后，import paddle 或 numpy 报 `numpy._core` 找不到，
但 `venv/bin/pip list` 里 numpy 明明装着。

**原因**：宿主环境（某些 Agent 平台、IDE、conda 包装器）把别的 site-packages
塞进了 `PYTHONPATH`。venv 的 python 启动时**优先**加载 `PYTHONPATH` 里的路径，
于是拿到了另一份 cp312 的 numpy，和 venv 里的版本对不上。

**处理**：本项目已在 re-exec 前清空 `PYTHONPATH`（见 `runtime.clean_env`）。
如果你手动调脚本，务必也清掉：

```bash
env -u PYTHONPATH ~/.local/share/ocrkit/venv/bin/python -m ocrkit.cli_ocr img.png
```

**不要**绕过 re-exec 直接裸跑 `venv/bin/python ocr.py`，那是踩坑的标准姿势。

### `ConvertPirAttribute2RuntimeAttribute not support`

**症状**：paddle 3.3.1 + PP-OCRv6 推理时崩溃，报 oneDNN 相关的 attribute 转换失败。

**原因**：paddlepaddle 3.3 的 oneDNN（MKLDNN）执行器对部分模型的算子支持不全。

**处理**：固定 `FLAGS_use_mkldnn=0` + `enable_mkldnn=False`，本项目默认已关。
**别打开**，这不是性能开关，是崩溃开关。

### 模型下载失败 / 卡在 `huggingface.co`

**症状**：首次运行长时间卡住，或报连接超时。

**原因**：`huggingface.co` 在国内多数网络不可达，而 PaddleX 默认按
aistudio → modelscope → huggingface 的顺序试源。

**处理**：默认已固定 `PADDLE_PDX_MODEL_SOURCE=BOS`（百度官方源，国内直连）。
海外环境想走 HF，设 `OCRKIT_MODEL_SOURCE=HUGGINGFACE`。

**注意**：`PADDLE_PDX_CACHE_HOME` 必须在 **import paddleocr 之前**设好，
paddlex 在 import 阶段就把缓存路径固化了。本项目把 `prepare_env()` 放在
`reexec_into_venv()` 之前，顺序不要调换。

### 装完 `ocrkit` 命令找不到

`pip install -e .` 装的是壳，重依赖在受管 venv 里。检查：

```bash
bash scripts/doctor.sh
```

---

## 二、识别质量

### 小字 / 淡字漏识别

按顺序试：

```bash
ocrkit img.png --scale 3                     # 放大（最有效）
ocrkit img.png --det-box-thresh 0.4          # 降低检测阈值
ocrkit img.png --min-score 0.3               # 别把低置信结果直接丢掉
```

默认策略是长边 < 1200px 自动放大 2 倍。如果原图本身分辨率就低，放大只是
插值，救不回来 —— 重新截图比调参数有用。

### IP / 编号里的 `O` `l` `S` 认错

OCR 会把 `0` 认成 `O`、`1` 认成 `l`、`5` 认成 `S`。本项目只在
**IP / 四段数字** 这种明确上下文里做纠正（`layout.fix_numeric_segments`），
不会全局替换 —— 全局替换会把 `Oracle`、`iOS` 一起毁掉。

被纠正的字段会在输出里标注（`--no-show-fixes` 可关）。**纠正结果仍需人工核对**，
不要当权威数据。

### `doc` 模式输出只有一个 `<img>`

**原因**：PP-StructureV3 的版面分析把整页判成 figure。示意图、拓扑图、
UI 截图都会触发，这是模型能力边界，不是参数问题。

**处理**：这类图改用 `--mode text`。`doc` 只对**真正的文档扫描件**
（书页、发票、报表）有意义。

### 行被拆碎 / 多行粘在一起

行聚类容差取「中位字高 × 0.6」与 6px 的较大值（`layout.ROW_TOL_RATIO`）。
字号混杂严重的长截图可能仍然不理想，此时用 `--raw` 拿原始框自己还原：

```bash
ocrkit img.png --raw --json out.json
```

JSON 里每个 box 有 `x/y/w/h/text/score`，自己按需分组比调容差可靠。

---

## 三、视觉模型通道

### `Connection refused` / 端口直接关掉

**症状**：请求立刻失败，`curl <endpoint>/v1/models` 返回 000，但主机 SSH 还能连。

**原因**：**模型服务进程已退出**，不是网络问题。小模型连续处理几张大图后，
内存累积未释放，容易被系统回收。实测连续 4 张大图（prompt 1100–2000 tokens）
后第 5 次请求就挂，且不会自愈。

**判断口诀**：

| 现象 | 含义 |
|---|---|
| `Connection refused` + 端口关闭 | 模型进程退出 |
| SSH 22 端口仍可连 | 主机正常，只是服务没了 |
| 端口 5000 开着 | macOS AirPlay 接收器，**不是**模型服务 |

**处理**：守护起来，别靠手动重启。

macOS（launchd）：

```xml
<!-- ~/Library/LaunchAgents/com.example.vlmserve.plist -->
<key>KeepAlive</key><true/>
<key>RunAtLoad</key><true/>
```

```bash
launchctl load ~/Library/LaunchAgents/com.example.vlmserve.plist
launchctl kickstart -k gui/$(id -u)/com.example.vlmserve   # 手动重启
```

Linux（systemd）：`Restart=always` + `RestartSec=5`。

**临时对策**：批量处理前重启一次服务；每 3–4 张休息几秒；缩小 `--max-side`
（1024 比 1536 显著省内存）。

### 返回 401，但服务明明是开的

**原因**：本地 OpenAI 兼容服务对 `/v1/models` 也校验鉴权。不带 key 探测
会得到 401，很容易误判成"服务没开"。

**处理**：探测时必须带 key（本项目已内置）。默认占位 key 是 `omlx`，
用 `LOCAL_VLM_API_KEY` 覆盖。

### 模型输出整屏感叹号 / 短句无限循环

**症状**：小模型（4bit 量化的 3B 级）在个别图片上陷入重复循环，
输出同一个字符刷满 `max_tokens`，或"右手拿车/左手拿车"反复几十遍。

**原因**：量化模型的解码退化，与 prompt 无关。

**处理**：本项目已内置检测（`engine_vlm.degenerate_reason`，能识别
单字符刷屏、连续重复、句子循环、行循环四种形态），命中后自动换一组
JPEG 编码参数重试（`quality/optimize`）。实测换编码即可恢复。

仍不行就换 provider。

### 免费云端模型一直 429

**症状**：`HTTP 429` / `code 1305`。

**原因**：智谱 GLM-4.6V-Flash 免费档被全网挤爆，**跟请求内容无关**。
64×64 的极小图也一样 429，说明是服务端排队。

**处理**（按推荐顺序）：

1. **换时段** —— 深夜到清晨明显宽松，定时任务挂 `cron 4 4 * * *`
2. **加长等待** —— `--retry 15`（约 25 分钟）
3. **换阿里百炼** —— 每个模型 100 万 token 免费额度，`--provider dashscope`
4. **充值** —— 付费模型基本不排队

**错误码口诀**：

| 码 | 含义 | 动作 |
|---|---|---|
| `1305` | 排队 | 等一下 |
| `1113` | 余额不足 | 别重试，换模型或充值 |
| `401` | key 无效 | 重新生成 |

### 模型说"看不见" / 答非所问

本地小模型的注意力扛不住长 prompt。两条经验：

1. **提问要具体**："列出设备名和 IP" 可以；"这张图在讲什么" 会开始编。
2. **系统提示要短**。实测一句话（`PROVIDERS["local"]["prompt_suffix"]`）最有效，
   写 6 行长纪律反而把输出格式搞崩。

---

## 四、性能

| 场景 | 实测耗时 | 备注 |
|---|---|---|
| text 模式，8 线程 | 约 20–23 秒/张 | 含模型加载；批量时后续更快 |
| doc 模式 | 约 100 秒/张 | 版面 + 表格 + 公式 |
| 本地 3B VLM，1536 长边 | 约 20 秒 | prefill 260 t/s，ttft 约 10s |
| 本地 3B VLM，1024 长边 | 约 13 秒 | 小字密集时精度下降 |

模型常驻内存约 3GB（PP-OCRv6 + PP-StructureV3）。并发跑多进程不会更快，
CPU 会先打满。

---

## 五、安全

- `ocrkit` 全程本地，**图片不出机器**。
- `ocrkit-look --provider local` 图片不出内网。
- 只有 `--provider zhipu / dashscope / moonshot` 才会把图片发到公网。
- 敏感图（密码、客户资料、身份证件）只用默认档。
- API key 不要写进 shell history（`--api-key` 会被记录），用环境变量或
  `~/.config/ocrkit/env`（建议 `chmod 600`）。
