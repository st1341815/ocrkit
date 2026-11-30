# 更新日志

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [1.0.0] - 2026-11-30

首个公开版本。从一套自用脚本整理而来，做了彻底的去环境耦合。

### 新增

- `ocrkit` 命令：本地 OCR，`text`（PP-OCRv6，取字+坐标）与 `doc`
  （PP-StructureV3，版面还原 Markdown/表格）两种模式，支持图片、目录、PDF。
- `ocrkit-look` 命令：视觉模型读图，本地 / 智谱 / 百炼 / Moonshot 四个 provider，
  支持把本地 OCR 结果注入提示词压住小模型编造。
- 受管 venv 机制：paddle 全家桶装在独立 venv，`scripts/install.sh` 一键部署，
  不污染系统环境。
- `scripts/doctor.sh`：环境自检（解释器、依赖版本、模型缓存、端点连通、PYTHONPATH 污染）。
- `skill/SKILL.md`：Agent 调用说明，可直接作为技能包使用。
- 22 个冒烟测试，不依赖 paddle，普通 Python 环境即可跑。

### 相比原始脚本的变化

- **移除全部硬编码路径**。运行时目录改为 `OCRKIT_HOME`，默认
  `$XDG_DATA_HOME/ocrkit`；不再假设任何宿主目录结构。
- **移除内置局域网端点**。原脚本默认指向一台特定的局域网机器，
  复用者的网络里不会有它。现在 `LOCAL_VLM_URL` / `LOCAL_VLM_MODEL`
  必须显式配置，未配置时给出可直接照抄的修复命令。
- **配置加载改为可选文件**。不再强制读取宿主环境的全局 env 文件，
  改为 `~/.config/ocrkit/env`（`OCRKIT_CONFIG_ENV` 可覆盖），且不覆盖已有环境变量。
- **修复环境变量时序 bug**。paddlex 在 import 阶段固化模型缓存路径，
  环境变量必须在 import 之前设置；原脚本靠偶然的调用顺序成立。
- **`--show-fixes` 支持关闭**。原脚本 `action="store_true"` 且 `default=True`，
  实际无法关闭。
- 错误信息通用化：诊断逻辑保留，去掉对特定机器、特定服务的指称。

### 已知限制

- PP-StructureV3（`doc` 模式）会把示意图 / 拓扑图 / UI 截图整页判成 figure，
  输出零文本。这类图必须走 `text` 模式。
- 本地小模型（3B 级）读字准，但被问「谁连谁」时会按分类名硬凑连线，
  拓扑推理请用云端大模型。
- 模型源默认走百度 BOS（国内可达）；海外网络建议 `OCRKIT_MODEL_SOURCE=HUGGINGFACE`。
- 仅测试了 Linux；macOS 理论可用但未验证（venv 路径已做兼容）。

[1.0.0]: https://github.com/st1341815/ocrkit/releases/tag/v1.0.0
