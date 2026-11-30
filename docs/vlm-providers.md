# 视觉模型 provider 配置

`ocrkit-look` 只要求端点兼容 **OpenAI Chat Completions**（`/v1/chat/completions`，
多模态 `image_url` 传 base64 data URL）。所以 vLLM、LM Studio、ollama、
llama.cpp server、各种 MLX 服务都能接。

## 内置 provider

| provider | 端点 | 默认模型 | key 环境变量 | 出网 |
|---|---|---|---|---|
| `local` | 需自配 | 需自配 | `LOCAL_VLM_API_KEY`（默认 `omlx`） | 否 |
| `zhipu` | `open.bigmodel.cn` | `glm-4.6v-flash`（免费） | `ZHIPU_API_KEY` | 是 |
| `dashscope` | `dashscope.aliyuncs.com` | `qwen3.7-plus` | `DASHSCOPE_API_KEY` | 是 |
| `moonshot` | `api.moonshot.cn` | `kimi-latest` | `MOONSHOT_API_KEY` | 是 |

每个 provider 带一套自己的默认参数（`engine_vlm.providers()`），因为本地小模型
和云端大模型的最优值差很远：

| 参数 | local | 云端 |
|---|---|---|
| `max_side` | 1536 | 2048 |
| `max_tokens` | 1500 | 4096–8192 |
| `timeout` | 600s | 180s |
| 重试退避 | `[3, 8, 20]` | `[5, 10, 20, 40, 60, 90, 120, 180]` |
| 注入 OCR 文本 | 否（实测更差） | 是 |

## 接自建服务

### 1. 确认端点活着

```bash
curl -H "Authorization: Bearer $KEY" http://192.168.1.10:8000/v1/models
```

**必须带 key**。本地服务对 `/v1/models` 也校验鉴权，不带会得到 401，
很容易误判成"服务没开"。

### 2. 配两个变量

```bash
export LOCAL_VLM_URL=http://192.168.1.10:8000/v1/chat/completions
export LOCAL_VLM_MODEL=<上一步返回的模型 id>
```

或者写进 `~/.config/ocrkit/env`（`chmod 600`）。

### 3. 干跑一次

```bash
ocrkit-look 图.png --ask "列出图中所有文字" --dry-run
```

`--dry-run` 会打印完整请求体（图片 base64 截断显示），不发请求、不花钱。
确认 URL / model / 图片尺寸都对，再去掉 `--dry-run`。

## 各服务的注意事项

### vLLM

```bash
vllm serve Qwen/Qwen2.5-VL-7B-Instruct --max-model-len 8192
# → http://127.0.0.1:8000/v1/chat/completions
```

vLLM 默认不校验 key，但 `ocrkit-look` 会照常发 `Authorization: Bearer omlx`，
无害。

### LM Studio

开 Local Server，端口默认 1234。模型 id 就是界面上显示的名字。

### ollama

```bash
ollama serve
export LOCAL_VLM_URL=http://127.0.0.1:11434/v1/chat/completions
export LOCAL_VLM_MODEL=qwen2.5vl:7b
```

ollama 的 OpenAI 兼容层对多模态支持随版本变化，先用 `--dry-run` 加一张小图
验证能通。

### MLX / omlx（Apple Silicon）

```bash
# 示例，参数按你的实际安装调整
omlx serve --model mlx-community/Qwen2.5-VL-3B-Instruct-4bit --port 8000
export LOCAL_VLM_URL=http://<mac-mini-ip>:8000/v1/chat/completions
export LOCAL_VLM_MODEL=Qwen2.5-VL-3B-Instruct-4bit
```

**务必配进程守护**（launchd `KeepAlive` 或 systemd `Restart=always`）——
小模型连续处理几张大图后容易因内存累积退出。详见
[`troubleshooting.md`](troubleshooting.md#connection-refused--端口直接关掉)。

## 模型选择

| 档位 | 代表 | 能干什么 | 不能干什么 |
|---|---|---|---|
| 3B 级（4bit） | Qwen2.5-VL-3B | 抄字、归类、说清 UI 元素用途 | 拓扑连线推理（会硬凑）、手写、密集小字 |
| 7B 级 | Qwen2.5-VL-7B | 结构理解明显好转 | 复杂表格、手写仍吃力 |
| 云端大模型 | GLM-4.6V / Qwen-VL-Max | 复杂版面、手写、表格 | 成本 |

**3B 的使用纪律**（实测总结）：

1. 提问要具体。"列出设备名和 IP" 可以；"这张图在讲什么" 会开始编。
2. 系统提示要短。一句话最有效，长纪律反而把输出格式搞崩。
3. 追拓扑推理别在 3B 上耗，直接上 7B 或云端。

## 成本

云端一张 2048px 图约 1.5–2K token。按 2026-11 价格：

| 模型 | 输入 | 输出 | 单张成本 |
|---|---|---|---|
| `glm-4.6v-flash` | 免费 | 免费 | 0（但常 429） |
| `glm-4.6v` | 1 元/M | 3 元/M | 约 0.002–0.01 元 |
| `qwen3.7-plus` | 有免费额度 | — | 0（额度内） |

偶尔用，月成本接近 0。批量处理前先估算：1000 张 × 0.005 元 ≈ 5 元。
