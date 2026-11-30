#!/usr/bin/env bash
# 环境自检。装完、报错时、换机器后先跑这个。
#
#   bash scripts/doctor.sh
#
# 只读不改，输出 ✅ / ⚠️ / ❌ 三级结论。
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="${OCRKIT_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/ocrkit}"
VENV_PY="$ROOT/venv/bin/python"
FAIL=0
WARN=0

ok()   { printf '  ✅ %s\n' "$*"; }
warn() { printf '  ⚠️  %s\n' "$*"; WARN=$((WARN+1)); }
bad()  { printf '  ❌ %s\n' "$*"; FAIL=$((FAIL+1)); }
head_() { printf '\n== %s ==\n' "$*"; }

echo "ocrkit doctor"
echo "仓库: $REPO_ROOT"
echo "运行时: $ROOT"

# ---------------------------------------------------------------- 1. 运行时目录
head_ "运行时目录"
if [ -d "$ROOT" ]; then
  ok "目录存在"
  SIZE=$(du -sh "$ROOT" 2>/dev/null | cut -f1)
  echo "     占用 $SIZE"
else
  bad "目录不存在 —— 先跑 bash scripts/install.sh"
fi

if [ -x "$VENV_PY" ]; then
  ok "venv python: $("$VENV_PY" -V 2>&1)"
else
  bad "venv python 不存在 —— 先跑 bash scripts/install.sh"
fi

# ---------------------------------------------------------------- 2. 依赖
head_ "依赖"
if [ -x "$VENV_PY" ]; then
  if ! env -u PYTHONPATH "$VENV_PY" - <<'PYEOF' 2>/dev/null
import importlib, sys
mods = [("paddle", "paddlepaddle"), ("paddleocr", "paddleocr"),
        ("paddlex", "paddlex"), ("PIL", "Pillow"),
        ("pypdfium2", "pypdfium2"), ("requests", "requests")]
missing = []
for mod, pkg in mods:
    try:
        m = importlib.import_module(mod)
        v = getattr(m, "__version__", "?")
        print(f"  ✅ {pkg:<14} {v}")
    except Exception as e:
        print(f"  ❌ {pkg:<14} 缺失 ({type(e).__name__})")
        missing.append(pkg)
sys.exit(1 if missing else 0)
PYEOF
  then
    FAIL=$((FAIL+1))
  fi
else
  warn "跳过（没有 venv）"
fi

# ---------------------------------------------------------------- 3. 模型缓存
head_ "模型缓存"
MODELS="$ROOT/models/official_models"
if [ -d "$MODELS" ] && [ -n "$(ls -A "$MODELS" 2>/dev/null)" ]; then
  ok "已缓存 $(ls -1 "$MODELS" | wc -l) 个模型"
  ls -1 "$MODELS" | sed 's/^/     · /'
else
  warn "没有缓存 —— 首次运行会下载约 300MB（doc 模式全套约 1GB）"
fi

# ---------------------------------------------------------------- 4. PYTHONPATH 污染
head_ "环境变量"
if [ -n "${PYTHONPATH:-}" ]; then
  warn "PYTHONPATH 非空，可能污染 venv 的 numpy（本项目会自动清空，但建议排查来源）"
  echo "     $PYTHONPATH"
else
  ok "PYTHONPATH 干净"
fi

if [ -n "${OCRKIT_MODEL_SOURCE:-}" ]; then
  ok "OCRKIT_MODEL_SOURCE=$OCRKIT_MODEL_SOURCE"
else
  echo "     OCRKIT_MODEL_SOURCE 未设，默认 BOS（国内可达）"
fi

# ---------------------------------------------------------------- 5. 视觉模型端点
head_ "视觉模型端点"
if [ -n "${LOCAL_VLM_URL:-}" ]; then
  ok "LOCAL_VLM_URL=$LOCAL_VLM_URL"
  KEY="${LOCAL_VLM_API_KEY:-omlx}"
  ROOT_URL="${LOCAL_VLM_URL%%/v1/*}"
  CODE=$(curl -s -o /tmp/.ocrkit_models.json -w '%{http_code}' -m 6 \
    -H "Authorization: Bearer $KEY" "$ROOT_URL/v1/models" 2>/dev/null || echo 000)
  case "$CODE" in
    200) ok "端点存活，模型: $(python3 -c 'import json;print(", ".join(m.get("id","") for m in json.load(open("/tmp/.ocrkit_models.json")).get("data",[])))' 2>/dev/null || echo '?')" ;;
    401|403) bad "HTTP $CODE —— 端点活着但 key 不对（LOCAL_VLM_API_KEY）" ;;
    000) bad "连不上 —— 检查地址，或服务进程是否已退出" ;;
    *) warn "HTTP $CODE" ;;
  esac
  rm -f /tmp/.ocrkit_models.json
else
  echo "     LOCAL_VLM_URL 未设 —— ocrkit-look 的 local provider 不可用"
  echo "     （纯取字不需要它；要用视觉通道就配 LOCAL_VLM_URL / LOCAL_VLM_MODEL）"
fi

for k in ZHIPU_API_KEY DASHSCOPE_API_KEY MOONSHOT_API_KEY; do
  if [ -n "${!k:-}" ]; then ok "$k 已配置"; fi
done

# ---------------------------------------------------------------- 6. 命令行可用性
head_ "命令行"
if command -v ocrkit >/dev/null 2>&1; then
  ok "ocrkit → $(command -v ocrkit)"
else
  warn "ocrkit 不在 PATH（可加 export PATH=\"$ROOT/venv/bin:\$PATH\"）"
fi
if command -v ocrkit-look >/dev/null 2>&1; then
  ok "ocrkit-look → $(command -v ocrkit-look)"
else
  warn "ocrkit-look 不在 PATH"
fi

# ---------------------------------------------------------------- 汇总
printf '\n'
if [ "$FAIL" -gt 0 ]; then
  printf '结论: ❌ %d 个致命问题，%d 个警告\n' "$FAIL" "$WARN"
  printf '先修致命项。排障见 docs/troubleshooting.md\n'
  exit 1
elif [ "$WARN" -gt 0 ]; then
  printf '结论: ⚠️ 可用，但有 %d 个警告\n' "$WARN"
  exit 0
else
  printf '结论: ✅ 一切正常\n'
  exit 0
fi
