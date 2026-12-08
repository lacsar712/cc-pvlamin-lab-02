# -*- coding: utf-8 -*-
"""PV02 红测包共享 pytest 夹具。

运行（工单 mandated 顺序）：
    /tmp/pvvenv/bin/pytest tests/test_pv02_trial_m.py \
        tests/test_pv02_trial_n.py tests/test_pv02_trial_dual.py -q
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 测试进程统一关闭逐提交 fsync（本沙箱 overlay 单次 fsync ~0.25s）。
# 仅影响测试临时库的崩溃耐久，不影响事务/锁/唯一索引语义；生产入口不加载 conftest。
os.environ.setdefault("PVLAMIN_SYNCHRONOUS", "OFF")

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
TESTS_DIR = Path(__file__).resolve().parent

for p in (str(BACKEND), str(TESTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest  # noqa: E402

from pv02_support import PV02Lab  # noqa: E402


@pytest.fixture
def pv02_lab(tmp_path, monkeypatch) -> PV02Lab:
    """每个测试一个独立临时 SQLite 库（PVLAMIN_DATA 指向 tmp/data）。"""
    return PV02Lab(tmp_path, monkeypatch)
