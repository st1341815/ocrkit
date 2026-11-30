"""冒烟测试：不依赖 paddle，普通 Python 环境就能跑。

    pip install -e ".[dev]"
    pytest -q
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from ocrkit import config  # noqa: E402
from ocrkit.layout import cluster_rows, fix_numeric_segments  # noqa: E402
from ocrkit import engine_vlm as vlm  # noqa: E402


# ---------------------------------------------------------------- 数字纠正
def test_fix_ip_shape():
    out, changed = fix_numeric_segments("网关 192.168.1.l0 不通")
    assert changed
    assert out == "网关 192.168.1.10 不通"


def test_fix_does_not_touch_words():
    """全局替换 O→0 会毁掉 Oracle / iOS，必须只动 IP 上下文。"""
    for text in ("Oracle 数据库", "iOS 18 更新", "O2O 业务"):
        out, changed = fix_numeric_segments(text)
        assert not changed, f"误伤: {text} -> {out}"
        assert out == text


def test_fix_clean_ip_untouched():
    out, changed = fix_numeric_segments("10.0.0.1")
    assert not changed
    assert out == "10.0.0.1"


# ---------------------------------------------------------------- 行聚类
def _box(x, y, w, h, text="t"):
    return {"x": x, "y": y, "w": w, "h": h,
            "cx": x + w / 2, "cy": y + h / 2, "text": text}


def test_cluster_same_line():
    boxes = [_box(0, 100, 50, 20, "左"), _box(200, 102, 50, 20, "右")]
    rows = cluster_rows(boxes)
    assert len(rows) == 1
    assert [b["text"] for b in rows[0]] == ["左", "右"], "同一行应按 x 排序"


def test_cluster_two_lines():
    boxes = [_box(0, 100, 50, 20), _box(0, 200, 50, 20)]
    assert len(cluster_rows(boxes)) == 2


def test_cluster_empty():
    assert cluster_rows([]) == []


def test_cluster_tolerates_tall_and_short_mix():
    """字号混杂时容差要能自适应，不能把两行粘一起。"""
    boxes = [_box(0, 100, 50, 60, "大"), _box(0, 240, 50, 12, "小")]
    assert len(cluster_rows(boxes)) == 2


# ---------------------------------------------------------------- provider 表
def test_providers_present():
    table = vlm.providers()
    for name in ("local", "zhipu", "dashscope", "moonshot"):
        assert name in table
        assert "url" in table[name]
        assert "key_env" in table[name]


def test_local_has_no_hardcoded_lan_address():
    """复用者的网络里不会有同一台机器，local 端点必须留空由用户配置。"""
    url = vlm.providers()["local"]["url"]
    if not os.environ.get("LOCAL_VLM_URL"):
        assert url == "", f"local provider 不应内置地址，实际: {url}"


def test_local_does_not_inject_ocr_by_default():
    """实测注入后 3B 精度反而下降，默认必须是纯视觉。"""
    assert vlm.providers()["local"]["ocr_inject"] is False


def test_cloud_providers_inject_ocr():
    for name in ("zhipu", "dashscope", "moonshot"):
        assert vlm.providers()[name].get("ocr_inject", True) is True


# ---------------------------------------------------------------- 退化检测
def test_degenerate_single_char():
    assert vlm.degenerate_reason("!" * 200, {}, 1500)


def test_degenerate_sentence_loop():
    text = "右手拿车。" * 30
    assert vlm.degenerate_reason(text, {}, 1500)


def test_degenerate_normal_text_passes():
    text = ("这是一段正常的说明文字。它包含多个句子，每个句子都不一样。"
            "第一句讲网络拓扑，第二句讲设备型号，第三句讲升级时间。"
            "内容分布在三行以上，足以绕过退化检测的阈值。")
    assert vlm.degenerate_reason(text, {}, 1500) == ""


def test_degenerate_empty():
    assert vlm.degenerate_reason("", {}, 1500)


# ---------------------------------------------------------------- 配置
def test_config_defaults_are_xdg(monkeypatch):
    monkeypatch.delenv("OCRKIT_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    home = config.data_home()
    assert home.name == "ocrkit"
    assert ".local/share" in str(home) or "AppData" in str(home)


def test_config_home_override(monkeypatch, tmp_path):
    monkeypatch.setenv("OCRKIT_HOME", str(tmp_path))
    assert config.data_home() == tmp_path.resolve()


def test_config_env_file_parsing(monkeypatch, tmp_path):
    p = tmp_path / "env"
    p.write_text("# 注释\n\nFOO=bar\nQUOTED='baz'\nEMPTY=\n", encoding="utf-8")
    monkeypatch.delenv("FOO", raising=False)
    monkeypatch.delenv("QUOTED", raising=False)
    loaded = config.load_env_file(p)
    assert os.environ["FOO"] == "bar"
    assert os.environ["QUOTED"] == "baz"
    assert set(loaded) >= {"FOO", "QUOTED"}


def test_config_env_file_does_not_override(monkeypatch, tmp_path):
    p = tmp_path / "env"
    p.write_text("KEEP=fromfile\n", encoding="utf-8")
    monkeypatch.setenv("KEEP", "fromenv")
    config.load_env_file(p)
    assert os.environ["KEEP"] == "fromenv", "已有环境变量优先级必须更高"


# ---------------------------------------------------------------- CLI 冒烟
def test_cli_help_runs(capsys):
    from ocrkit.cli_ocr import build_parser
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--help"])
    assert exc.value.code == 0


def test_cli_look_help_runs():
    from ocrkit.cli_vlook import build_parser
    with pytest.raises(SystemExit) as exc:
        build_parser().parse_args(["--help"])
    assert exc.value.code == 0


def test_cli_requires_input():
    from ocrkit.cli_ocr import build_parser
    with pytest.raises(SystemExit):
        build_parser().parse_args([])
