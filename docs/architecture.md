# 设计说明

## 为什么拆成两条通道

一个直觉上很自然的想法是："让视觉模型既读字又理解关系，一步到位。"

实测不行。2026-11 在同一批图上做过对照：

| 任务 | 纯本地 OCR | 3B VLM 纯视觉 | OCR + VLM 双通道 |
|---|---|---|---|
| 抄 IP / 编号 / 型号 | 全对 | 小字会看错、会补全 | 全对（以 OCR 为准） |
| 说清拓扑连线 | 完全不懂 | 会按分类名字典序硬凑 | 仍需人工确认 |
| 密集中文小字 | 略漏，放大可救 | 明显漏 | 略漏 |
| 手写体 | 差 | 差 | 差 |
| 成本 | 0 | 0（本地）/ 按 token（云端） | 同左 |
| 速度 | 20s | 3–20s | 20s + 20s |

结论：

- **取字**这件事，传统 OCR 至今仍优于小模型。它逐字符识别，不会"凭常识补全"，
  IP、金额、编号这类必须精确的字段只信它。
- **理解关系**这件事，OCR 完全无能，因为它的输出就是「一堆带坐标的字符串」，
  没有语义。
- 所以两者不是替代关系，是**分工**。

`ocrkit` 只做第一件事，`ocrkit-look` 做第二件，并可以选择把第一件的产物
注入到第二件的 prompt 里。

## 双通道的注入策略

`engine_vlm.SYSTEM_PROMPT` 里有五条规则，核心是第一条：

> 图中所有文字一律以本地 OCR 结果为准。OCR 是逐字符机器识别，不会编造；
> 你自己的目视读取可能看错。若两者冲突，信 OCR。

配合"OCR 只提供字和坐标，不提供关系，你的价值是补上关系"这条分工声明，
模型的行为会明显收敛：不再复述全文，而是专注说结构。

**但本地小模型默认不注入**。这是实测出来的反直觉结论：

| 输入 | 纯视觉 | 注入 OCR |
|---|---|---|
| UI 截图 709×1536 | 100%（3.0s） | 0–100% 波动（5.8s） |
| 小字发票 900×1150 | 100% | 100%（多花 0.9s） |
| 正文通知 820×1000 | 100% | 90% |

注入反而让 3B 变差：长 context 挤占了它的注意力，而且注入前要白跑一次
本地 OCR（7–26 秒）。所以 `local` provider 的 `ocr_inject` 默认 `False`，
云端 provider 默认 `True`（大模型吃得住长 context，且 OCR 能压住幻觉）。

## 为什么用受管 venv

PaddleOCR 的依赖链咬得很死：`paddlepaddle==3.3.1` + `paddleocr==3.7.0` +
`paddlex[ocr]==3.7.2` + 特定 numpy/opencv。装进系统 Python 或用户的主
venv，十有八九和已有包打架。

所以：

- `pip install ocrkit` 只装一个**零依赖的壳**（纯标准库）
- 重依赖装在 `$OCRKIT_HOME/venv`
- 命令启动时检查"需要的模块能不能 import"，不能就 re-exec 到受管 venv

代价是启动多一次进程替换（毫秒级），换来的是**绝不污染调用方环境**。

`ocrkit-look` 用 `pip install "ocrkit[vlm]"` 时装进当前环境也能正常工作 ——
它只需要 `requests` + `Pillow` + `pypdfium2`，不碰 paddle。

## PYTHONPATH 这一课

re-exec 到 venv 并不总是有效。如果宿主进程的 `PYTHONPATH` 里有另一份
site-packages（Agent 平台、IDE、conda 包装器都爱这么干），venv 的 python
启动时会**优先**加载那里面的包，于是：

```
ModuleNotFoundError: numpy._core
```

venv 里 numpy 明明装着，却加载了别处的 numpy —— 因为 venv 的 `sys.path`
里 `PYTHONPATH` 排在 site-packages 前面。

解法只有一个：re-exec 前把 `PYTHONPATH` 从环境里摘掉。本项目在
`runtime.clean_env()` 里统一处理，调子进程时也用同一套环境。

例外是「源码模式运行」：这时需要把 `src/` 放进 `PYTHONPATH`，子进程才能
`python -m ocrkit.cli_ocr`。但只放这一个目录，不放任何 site-packages ——
污染源是别的 site-packages，不是 PYTHONPATH 本身。

## 环境变量必须早于 import

paddlex 在 **import 阶段**就读取 `PADDLE_PDX_CACHE_HOME` 并固化成模块级常量。
之后再怎么 `os.environ[...] = ...` 都没用。

所以 `cli_ocr.main()` 的顺序是固定的：

```python
engine_ocr.prepare_env()                    # 先设环境变量
runtime.reexec_into_venv(..., "paddleocr")  # 再 re-exec / import
```

调换这两行，模型就会下载到默认目录（`~/.paddlex`）而不是 `OCRKIT_HOME/models`。
这个 bug 在开发时踩过一次，症状是"缓存明明在，却重新下载了 60MB"。

## 参数默认值背后的实测

| 默认值 | 依据 |
|---|---|
| `--threads 8` | 8 线程后吞吐不再明显提升，CPU 先打满 |
| 小图自动 2x（长边 <1200） | 覆盖绝大多数手机截图，又不至于把正常图白白放大拖慢 |
| `--det-box-thresh 0.6` | 再低会引入大量噪声框；淡图才降到 0.4 |
| 行聚类容差 = 中位字高 × 0.6 | 纯像素容差会把小字行粘一起，纯比例容差会拆开大字行 |
| local `max_side 1536` | 1024 快但小字精度下降；2048 收益不明显、内存翻倍 |
| 云端 `max_side 2048` | 大模型吃得住，且 token 成本可接受 |
| local `max_tokens 1500` | 3B 输出很少超过；设大只会放大退化风险 |
| local 重试 `[3, 8, 20]` 秒 | 本地不会 429，崩了也不会自愈，快速失败好过傻等 |

## 不做什么

- **不做 PDF 排版还原成 HTML**：PP-StructureV3 能给 Markdown，够用；
  再做一层 HTML 只会增加维护面。
- **不做手写识别**：现有引擎都差，接了也是坑。
- **不做图像内容理解**（这是什么牌子、什么情绪）：那是 VLM 的事，不是 OCR 的。
- **不在本机 CPU 上跑视觉语言模型**：试过 PaddleOCR-VL 0.9B，拓扑图整页判成
  figure，强制 OCR 后 10 分钟不收敛，常驻 6.4GB 内存。要理解就借 GPU 或云端。
