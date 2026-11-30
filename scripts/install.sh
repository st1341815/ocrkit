#!/usr/bin/env bash
# 安装 ocrkit 运行时：独立 venv + PaddleOCR 依赖 + 模型预热。
#
# 用法：
#   bash scripts/install.sh                 # 默认装到 $XDG_DATA_HOME/ocrkit
#   bash scripts/install.sh /opt/ocrkit     # 指定目录
#   OCRKIT_HOME=/opt/ocrkit bash scripts/install.sh
#   bash scripts/install.sh --no-warm       # 跳过模型预热（离线/按需下载）
#
# 为什么不直接 pip install：paddle 全家桶约 1.4GB，且 numpy/opencv 版本咬得
# 很死，装进系统 Python 容易和宿主机其它项目打架。装到独立 venv 最省事。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WARM=1
ROOT=""

for arg in "$@"; do
  case "$arg" in
    --no-warm) WARM=0 ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) ROOT="$arg" ;;
  esac
done

: "${ROOT:=${OCRKIT_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/ocrkit}}"
export OCRKIT_HOME="$ROOT"

echo "==> 安装目录: $ROOT"
mkdir -p "$ROOT"

# ---------------------------------------------------------------- 解释器
pick_python() {
  for cand in "${OCRKIT_PY:-}" python3.12 python3.13 python3.11 python3; do
    [ -n "$cand" ] || continue
    if command -v "$cand" >/dev/null 2>&1; then
      if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
        echo "$cand"
        return 0
      fi
    fi
  done
  return 1
}

PY="$(pick_python)" || {
  echo "找不到可用的 Python（需要 >= 3.9）。装一个，或用 OCRKIT_PY 指定。"
  exit 1
}
echo "==> 解释器: $PY ($("$PY" -V 2>&1))"

# ---------------------------------------------------------------- venv
if [ ! -x "$ROOT/venv/bin/python" ]; then
  echo "==> 创建 venv"
  # PYTHONPATH 里如果有别的 site-packages，venv 会被污染（numpy._core 报错）
  env -u PYTHONPATH "$PY" -m venv "$ROOT/venv"
fi
VPY="$ROOT/venv/bin/python"

echo "==> 升级 pip"
env -u PYTHONPATH "$VPY" -m pip install --no-cache-dir --upgrade pip >/dev/null

echo "==> 安装依赖（约 1.4GB，首次 3-10 分钟，看网速）"
env -u PYTHONPATH "$VPY" -m pip install --no-cache-dir \
  "paddlepaddle==3.3.1" "paddleocr==3.7.0" "paddlex[ocr]==3.7.2" \
  "Pillow>=10.0" "pypdfium2>=4.0" "requests>=2.28"

echo "==> 以可编辑模式安装 ocrkit 本体"
env -u PYTHONPATH "$VPY" -m pip install --no-cache-dir --no-deps -e "$REPO_ROOT"

mkdir -p "$ROOT/models" "$ROOT/tmp"

# ---------------------------------------------------------------- 预热
if [ "$WARM" = "1" ]; then
  echo "==> 预热模型（首次从 $("$VPY" -c 'import os;print(os.environ.get("OCRKIT_MODEL_SOURCE","BOS"))') 源下载约 300MB）"
  env -u PYTHONPATH \
    PADDLE_PDX_MODEL_SOURCE="${OCRKIT_MODEL_SOURCE:-BOS}" \
    PADDLE_PDX_CACHE_HOME="$ROOT/models" \
    PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
    FLAGS_use_mkldnn=0 \
    "$VPY" - <<'PYEOF'
from paddleocr import PaddleOCR
PaddleOCR(lang="ch", use_doc_orientation_classify=False, use_doc_unwarping=False,
          use_textline_orientation=False, enable_mkldnn=False, cpu_threads=8)
print("PP-OCRv6 ready")
PYEOF
else
  echo "==> 跳过模型预热（首次运行时会自动下载）"
fi

echo "==> 完成。自检："
env -u PYTHONPATH "$VPY" -c "import paddleocr, paddle; print('paddleocr', paddleocr.__version__, '| paddle', paddle.__version__)"
du -sh "$ROOT" 2>/dev/null || true
echo
echo "把这两行加进 shell 配置，就能直接敲 ocrkit："
echo "  export PATH=\"$ROOT/venv/bin:\$PATH\""
echo "  export OCRKIT_HOME=\"$ROOT\""
