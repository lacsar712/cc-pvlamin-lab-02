# -*- coding: utf-8 -*-
"""PV02（cc-pvlamin-lab / 实例 pvlamin-02 / 端口 14501）三源红测共享夹具。

场景锚点（工单原话）：
- “夹具 TRIAL-ROW-3” = 串焊排版卡 ``TRIAL-ROW-3``（glass_lot=GLAS-ROW-3，
  cell_count=36.0，status=``试排``），试排徽常亮、未清账抬正。
- “偷开正式层压” = 在试排态下经旧写口/直插向 ``lamin_batch`` 写入
  status=``正式`` 的层压批（如 ``BATC-TRIAL-3-ROGUE``），形成
  “正式层压边已在而排版主边仍试排”的挂红现场——真空台据此把试排层压
  误刷成可抽真空假绿。
- 每个测试在夹具设置好 ``PVLAMIN_DATA`` 并把 ``db.DATA/DB_PATH`` 全局
  指到临时库之后才导入业务模块，保证测试间账实隔离。

双层调用：服务层（``services.trial_lock`` 等）与框架无关的
``http_core.handle``（与 backend/main.py 的 Falcon 适配同一入口）。
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

FRONTEND_DIR = Path(__file__).resolve().parents[1] / "frontend"

# ---- 工单钉死的业务词汇与错误码（实现必须逐字一致） ----
TRIAL_ROW_NO = "TRIAL-ROW-3"
TRIAL_GLASS_LOT = "GLAS-ROW-3"
TRIAL_CELL_COUNT = 36.0
TRIAL_STATUS = "试排"
FORMAL_STATUS = "正式"

LAB_USER = "dispatcher"
OBSERVER_USER = "observer"
LAB_PASSWORD = "pvlamin"
TOKEN_HDR = "X-Pvlamin-Token"
COOKIE_NAME = "pvlamin_session"

CODE_TRIAL_ROW_LOCK = "PV02_TRIAL_ROW_LOCK"
CODE_LAYOUT_NOT_FORMAL = "PV02_LAYOUT_NOT_FORMAL"
CODE_LAYOUT_MISSING = "PV02_LAYOUT_MISSING"
CODE_DUP_FORMAL_BATCH = "PV02_DUP_FORMAL_BATCH"

# 三面同锁的读轨名称
TRACK_FORMAL = "formal"   # 正式读轨（绿灯，可压/可挂曲线）
TRACK_LOCKED = "locked"   # 红锁检疫轨（正式边 × 试排/非正/缺卡）
TRACK_TRIAL = "trial"     # 琥珀练习轨（非正状态批）
TRACK_SHADOW = "shadow"   # 乙路旁路影子票（永不混入正式读轨）


class PV02Lab:
    """每个测试一个临时 SQLite 库；封装服务层与 http_core 双层调用。"""

    def __init__(self, tmp_path, monkeypatch) -> None:
        self.tmp_path = Path(tmp_path)
        self.data_dir = self.tmp_path / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv("PVLAMIN_DATA", str(self.data_dir))
        monkeypatch.setenv("LAB_FRONTEND", str(FRONTEND_DIR))
        # 沙箱慢 fsync：测试库为一次性临时库，关闭逐提交 fsync，
        # 把每用例 4~6s 的建库开销压到毫秒级（事务/锁语义不变）。
        monkeypatch.setenv("PVLAMIN_SYNCHRONOUS", "OFF")
        import db  # noqa: E402
        # 双保险：即使 db 已被提前导入，也把路径全局指到本测试临时库。
        db.DATA = self.data_dir
        db.DB_PATH = self.data_dir / "pvlamin.sqlite3"
        self.db = db
        from seed import seed_data  # noqa: E402
        seed_data()
        self._ensure_anchor()
        self._token = None

    # ------------------------------------------------------------------
    # 基础查询 / 跨表联查
    # ------------------------------------------------------------------
    def connect(self):
        return self.db.connect()

    def _ensure_anchor(self) -> dict:
        """确保 TRIAL-ROW-3 试排锚点存在（种子已含则直接取回）。"""
        from services import strings_svc
        rows = [r for r in strings_svc.list_items(500)
                if r["layout_no"] == TRIAL_ROW_NO]
        if rows:
            return dict(rows[0])
        return strings_svc.create_item({
            "layout_no": TRIAL_ROW_NO,
            "glass_lot": TRIAL_GLASS_LOT,
            "cell_count": TRIAL_CELL_COUNT,
            "status": TRIAL_STATUS,
            "note": "夹具 TRIAL-ROW-3：试排样条未清账抬正（pv02 试排锁锚点）",
        }, "seeder")

    def layout_row(self, layout_no: str = TRIAL_ROW_NO) -> dict:
        from services import strings_svc
        for r in strings_svc.list_items(500):
            if r["layout_no"] == layout_no:
                return r
        raise AssertionError(f"缺少串焊排版卡 {layout_no}")

    def layout_id(self, layout_no: str = TRIAL_ROW_NO) -> int:
        return int(self.layout_row(layout_no)["id"])

    def count_batches(self, layout_no: str | None = None,
                      status: str | None = None,
                      batch_no: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS c FROM lamin_batch WHERE 1=1"
        args: list = []
        if layout_no is not None:
            sql += " AND layout_no=?"; args.append(layout_no)
        if status is not None:
            sql += " AND status=?"; args.append(status)
        if batch_no is not None:
            sql += " AND batch_no=?"; args.append(batch_no)
        with self.connect() as conn:
            return int(conn.execute(sql, args).fetchone()["c"])

    def batch_rows(self, layout_no: str | None = None) -> list[dict]:
        sql = "SELECT * FROM lamin_batch WHERE 1=1"
        args: list = []
        if layout_no is not None:
            sql += " AND layout_no=?"; args.append(layout_no)
        sql += " ORDER BY id"
        with self.connect() as conn:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]

    def count_vacuums(self, batch_no: str | None = None) -> int:
        with self.connect() as conn:
            if batch_no is None:
                return int(conn.execute("SELECT COUNT(*) c FROM vacuum_segment").fetchone()["c"])
            return int(conn.execute(
                "SELECT COUNT(*) c FROM vacuum_segment WHERE batch_no=?", (batch_no,)
            ).fetchone()["c"])

    def table_rows(self, table: str) -> list[dict]:
        try:
            with self.connect() as conn:
                return [dict(r) for r in conn.execute(
                    f"SELECT * FROM {table} ORDER BY id"
                ).fetchall()]
        except Exception:
            return []

    def claim_rows(self) -> list[dict]:
        """开批切流账册 lamin_open_claim（甲路认领/拒单 + 乙路影子留痕）。"""
        return self.table_rows("lamin_open_claim")

    def ledger_rows(self) -> list[dict]:
        """乙路旁路意图账册 trial_open_ledger。"""
        return self.table_rows("trial_open_ledger")

    def shadow_rows(self) -> list[dict]:
        """乙路两轨影子层压票 shadow_lamin_ticket。"""
        return self.table_rows("shadow_lamin_ticket")

    def archive_rows(self) -> list[dict]:
        """升正后的试排只读归档 trial_archive。"""
        return self.table_rows("trial_archive")

    # ------------------------------------------------------------------
    # 红盘场景植入
    # ------------------------------------------------------------------
    def plant_rogue_formal_batch(
        self,
        batch_no: str = "BATC-TRIAL-3-ROGUE",
        layout_no: str = TRIAL_ROW_NO,
        status: str = FORMAL_STATUS,
        stack_pcs: float = 3.0,
        note: str = "夹具 TRIAL-ROW-3 偷开正式层压（旧写口遗留脏边，红盘复现）",
    ) -> int:
        """直插一条正式层压边，模拟修复前无门闩写口造成的挂红现场。

        刻意绕过所有服务门闩与账册双写——这正是工单要求先复现的
        “正式层压已在而排版仍试排”。
        """
        from db import now_iso
        ts = now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO lamin_batch(batch_no,layout_no,stack_pcs,status,note,actor,"
                "created_at,updated_at,track) VALUES (?,?,?,?,?,?,?,?, 'formal')",
                (batch_no, layout_no, stack_pcs, status, note,
                 "rogue-opener", ts, ts),
            )
            conn.commit()
            return int(cur.lastrowid)

    def plant_practice_batch(self, batch_no: str = "BATC-TRIAL-3-PRAC",
                             layout_no: str = TRIAL_ROW_NO,
                             status: str = "试压") -> int:
        """试排名下的非正练习层压批（琥珀轨，不得刷绿）。"""
        from services import batches_svc
        item = batches_svc.create_item({
            "batch_no": batch_no, "layout_no": layout_no,
            "stack_pcs": 2.0, "status": status, "note": "试排练习层压（琥珀轨）",
        }, LAB_USER)
        return int(item["id"])

    def make_formal_layout(self, layout_no: str = "LAYOUT-OK",
                           glass_lot: str = "GLAS-OK",
                           cell_count: float = 24.0) -> int:
        """造一条已清账抬正为「正式」的串焊排版卡（健康对照上游）。"""
        from services import strings_svc
        item = strings_svc.create_item({
            "layout_no": layout_no, "glass_lot": glass_lot,
            "cell_count": cell_count, "status": TRIAL_STATUS,
            "note": "对照排版：试排清账验片通过待抬正",
        }, LAB_USER)
        strings_svc.update_status(int(item["id"]), FORMAL_STATUS, LAB_USER)
        return int(item["id"])

    def make_formal_batch(self, batch_no: str = "BATC-OK-1",
                           layout_no: str = "LAYOUT-OK",
                           stack_pcs: float = 4.0) -> int:
        """经（已加闩的）通用层压写口造一条健康正式批。"""
        from services import batches_svc
        item = batches_svc.create_item({
            "batch_no": batch_no, "layout_no": layout_no,
            "stack_pcs": stack_pcs, "status": FORMAL_STATUS,
            "note": "健康正式层压批（正式排版 × 正式批）",
        }, LAB_USER)
        return int(item["id"])

    # ------------------------------------------------------------------
    # HTTP 适配层（与 backend/main.py 同一个 http_core.handle）
    # ------------------------------------------------------------------
    def login(self, username: str = LAB_USER, password: str = LAB_PASSWORD) -> str:
        if self._token and username == LAB_USER:
            return self._token
        token = self.login_fresh(username, password)
        if username == LAB_USER:
            self._token = token
        return token

    def login_fresh(self, username: str = LAB_USER, password: str = LAB_PASSWORD) -> str:
        st, data = self.handle(
            "POST", "/api/login", {"username": username, "password": password}
        )
        assert st == 200, (st, data)
        assert isinstance(data, dict) and data.get("token"), data
        return data["token"]

    def handle(self, method: str, path: str, body: dict | None = None,
               token: str | None = None):
        """调用 http_core.handle，返回 (status, parsed_json_or_bytes)。"""
        import http_core
        headers: dict = {}
        if token is None and self._token:
            token = self._token
        if token:
            headers[TOKEN_HDR] = token
        st, b, _ct, _set_c, _del_c, _redir = http_core.handle(
            method, path, body or {}, {}, headers
        )
        try:
            parsed = json.loads(b.decode("utf-8"))
        except Exception:
            parsed = b
        return st, parsed

    def open_batch_card(self, layout_id: int, payload: dict,
                        token: str | None = None):
        """钉在串焊排版详情的正式层压口：POST /api/strings/{id}/open-batch（甲路）。"""
        return self.handle("POST", f"/api/strings/{layout_id}/open-batch",
                           payload, token=token)

    def post_intent(self, payload: dict, token: str | None = None):
        """乙路：开批意图沉旁路账册 + 影子票双写。"""
        return self.handle("POST", "/api/trial/intent", payload, token=token)

    def promote(self, payload: dict, token: str | None = None):
        """排版升正：影子票转正式层压集合，试排包进只读归档。"""
        return self.handle("POST", "/api/trial/promote", payload, token=token)

    # ------------------------------------------------------------------
    # 并发双请求
    # ------------------------------------------------------------------
    def race_open_batch(self, layout_id: int, payloads: list[dict],
                        tokens: list[str | None] | None = None):
        """同一排版卡并发双开正式层压：Barrier 保证两路同时打出。

        返回与 payloads 同序的 [(label, status, data), ...]；
        每路独立 token 时即“两路独立登录会话”争用。
        """
        barrier = threading.Barrier(len(payloads))
        results: list[tuple | None] = [None] * len(payloads)

        def worker(idx: int, payload: dict) -> None:
            barrier.wait()
            try:
                tk = tokens[idx] if tokens else None
                st, data = self.open_batch_card(layout_id, payload, token=tk)
                results[idx] = (payload.get("batch_no", str(idx)), st, data)
            except Exception as e:  # noqa: BLE001 - 测试需收集每一路结局
                results[idx] = (
                    payload.get("batch_no", str(idx)), 500,
                    {"error": str(e), "code": getattr(e, "code", None),
                     "exc": type(e).__name__},
                )

        threads = [threading.Thread(target=worker, args=(i, p))
                   for i, p in enumerate(payloads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        return results  # type: ignore[return-value]

    def race_intent(self, payloads: list[dict],
                    tokens: list[str | None] | None = None):
        """乙路并发意图：同样 Barrier 双发，返回 [(label, status, data)]。"""
        barrier = threading.Barrier(len(payloads))
        results: list[tuple | None] = [None] * len(payloads)

        def worker(idx: int, payload: dict) -> None:
            barrier.wait()
            try:
                tk = tokens[idx] if tokens else None
                st, data = self.post_intent(payload, token=tk)
                results[idx] = (payload.get("request_id", str(idx)), st, data)
            except Exception as e:  # noqa: BLE001
                results[idx] = (payload.get("request_id", str(idx)), 500,
                                {"error": str(e), "code": getattr(e, "code", None),
                                 "exc": type(e).__name__})

        threads = [threading.Thread(target=worker, args=(i, p))
                   for i, p in enumerate(payloads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        return results  # type: ignore[return-value]
