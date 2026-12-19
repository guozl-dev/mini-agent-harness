"""Local Edge collection. Data stays separate from confirmed sales and stock."""

import csv
import io
import json
import re
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

from examples.shop_sync import HEADER


def read_pages(history=False):
    try:
        output = subprocess.check_output(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(Path(__file__).with_name("read_goofish.ps1")),
                "-History" if history else "-Batch",
            ],
            timeout=45 if history else 25,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return json.loads(output)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ValueError("无法读取 Edge，请检查 Windows 无障碍服务及页面") from exc


def products(rows):
    if not any(r["v"] == "我卖出的" for r in rows):
        return
    for i, r in enumerate(rows):
        if r["l"] != "/item" or not r["k"] or "feeds-item-wrap" not in r["c"]:
            continue
        text = r["v"].strip()
        if not text or re.search("已售出|已下架|已卖出", text):
            continue
        price = re.search(r"[¥￥]\s*(\d+(?:\s*\.\s*\d{1,2})?)", text)
        uncertain = i > 0 and "itemStatus" in rows[i - 1]["c"]
        yield (
            "商品",
            r["k"],
            [
                r["k"],
                text[: price.start()].strip() if price else text,
                re.sub(r"\s", "", price[1]) if price else "",
                "状态待核实" if uncertain else "在售候选",
            ],
        )


def messages(rows, history=False):
    active = []
    starts = [i for i, r in enumerate(rows) if "conversation-item--" in r["c"]]
    for i, j in zip(starts, starts[1:] + [len(rows)], strict=False):
        values = []
        for r in rows[i + 1 : j]:
            if "chat-main" in r["c"] or "sidebar-item-wrap" in r["c"]:
                break
            if r["t"] == "Text" and r["v"].strip():
                values.append(r["v"].strip())
        if len(values) < 3 or values[0] in {
            "系统消息",
            "互动消息",
            "闲鱼小助手",
            "闲鱼管家",
            "通知消息",
            "交易消息",
            "服务通知",
            "闲鱼官方",
            "闲鱼通知",
            "活动消息",
            "闲鱼客服",
            "闲鱼福利社",
            "平台通知",
            "系统通知",
            "闲鱼号外",
            "闲鱼币",
            "闲鱼社区",
            "官方消息",
            "闲鱼小法庭",
        }:
            continue
        fields = [values[0], values[-2], values[-1]]
        yield "消息", json.dumps(fields), fields
        if "conversation-item-active--" in rows[i]["c"]:
            active.append(values[0])

    if len(active) != 1:
        return
    # On the inspected layout the peer avatar precedes the message body.
    # Own replies put the avatar last. Skip ambiguous layouts.
    occurrences = {}
    items = [i for i, r in enumerate(rows) if "ant-list-item" in r["c"].split()]
    for i, j in zip(items, items[1:] + [len(rows)], strict=False):
        group = rows[i + 1 : j]
        avatars = [k for k, r in enumerate(group) if r["c"].startswith("avatar--")]
        bodies = [k for k, r in enumerate(group) if "message-content--" in r["c"]]
        if len(avatars) != 1 or len(bodies) != 1 or (not history and avatars[0] >= bodies[0]):
            continue
        texts = []
        for r in group[bodies[0] + 1 :]:
            if r["t"] != "Text":
                break
            if r["v"].strip():
                texts.append(r["v"].strip())
        if texts:
            fields = [
                active[0],
                "对方消息" if avatars[0] < bodies[0] else "我的回复",
                " ".join(texts),
            ]
            key = json.dumps(fields)
            occurrences[key] = occurrences.get(key, 0) + 1
            if occurrences[key] > 1:
                key += f"#{occurrences[key]}"
            yield "消息", key, fields


def parse(pages):
    records = {}
    for page in pages:
        rows = page["rows"]
        if any(r["v"] in {"请先登录", "安全验证", "扫码登录", "滑块验证"} for r in rows):
            raise ValueError("请手动完成登录或验证后再读取")
        parser = {
            "/personal": products,
            "/published": products,
            "/im": messages,
        }.get(page["path"])
        if parser:
            for kind, key, fields in parser(rows):
                if (kind, key) in records and records[kind, key] != fields:
                    raise ValueError("同一记录出现不同内容，请关闭重复页面后重试")
                records[kind, key] = fields
    return records


class Inbox:
    def __init__(self, database):
        self.path = database.with_name(database.name + ".edge.sqlite3")
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.worker = None
        self.paging = False
        self.phone = False
        self.previous = None
        self.status = "尚未读取"

    def collect(self, phone=False):
        if not self.lock.acquire(False):
            raise ValueError("正在读取，请稍后刷新")
        try:
            if phone:
                from scripts.phone_sales import read_phone

                records = {}
                automatic = threading.current_thread() is self.worker
                current, sales = read_phone(
                    self.stop if automatic else None, self.previous if automatic else None
                )
                if automatic and (self.stop.is_set() or not sales):
                    self.status = time.strftime("%H:%M:%S") + " 手机列表无变化"
                    return
                for kind, key, fields in sales:
                    if kind == "订单" and (kind, key) in records:
                        raise ValueError("订单号重复，请核对页面")
                    records[kind, key] = fields
            else:
                records = parse(read_pages())
            if not records:
                raise ValueError("未识别到记录，请让 Edge 显示闲鱼卖家订单、本人商品或消息列表")
            count = self.save(records)
            if phone:
                self.previous = current
            self.status = (
                time.strftime("%H:%M:%S") + f"  读取 {len(records)} 条，新增或更新 {count} 条"
            )
        finally:
            self.lock.release()

    @staticmethod
    def checkpoint(db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='fast_checkpoint'").fetchone():
            row = db.execute("SELECT page,cards FROM fast_checkpoint WHERE id=1").fetchone()
            if row:
                return {"page": row[0], "cards": json.loads(row[1])}
        return None

    def save(self, records, checkpoint=None):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS inbox (
                kind TEXT, ref TEXT, payload TEXT, updated INTEGER, PRIMARY KEY(kind,ref))""")
            changed = db.total_changes
            db.executemany(
                """INSERT INTO inbox VALUES(?,?,?,?)
                ON CONFLICT(kind,ref) DO UPDATE SET payload=excluded.payload,
                updated=excluded.updated
                WHERE inbox.payload<>excluded.payload""",
                [(k, r, json.dumps(v), time.time_ns()) for (k, r), v in records.items()],
            )
            count = db.total_changes - changed
            if checkpoint:
                db.execute("""CREATE TABLE IF NOT EXISTS fast_checkpoint (
                    id INTEGER PRIMARY KEY, page INTEGER NOT NULL, cards TEXT NOT NULL)""")
                db.execute("INSERT OR REPLACE INTO fast_checkpoint VALUES(1,?,?)", checkpoint)
        return count

    def batch(self, chats, pages=5):
        from scripts.phone_sales import paginate

        if not self.lock.acquire(False):
            self.status = "其他读取尚未结束"
            return
        seen = {}
        count = page = 0
        try:
            fast = chats in ("fast", "full", "resume")
            offset = streak = 0
            anchor = None
            known = set()
            if fast and self.path.exists():
                with closing(sqlite3.connect(self.path)) as db:
                    if chats == "resume":
                        anchor = self.checkpoint(db)
                    elif (
                        chats == "fast"
                        and db.execute("SELECT 1 FROM sqlite_master WHERE name='inbox'").fetchone()
                    ):
                        known = set(db.execute("SELECT kind,ref FROM inbox WHERE kind='速览'"))
            if chats == "resume":
                if not anchor:
                    raise ValueError("没有可续扫的断点")
                offset = anchor["page"] - 1
            for page, rows in paginate("fast" if fast else chats, self.stop, pages):
                checkpoint = None
                if fast:
                    cards = [fields for _, _, fields in rows]
                    if anchor and page == 1 and cards != anchor["cards"]:
                        raise ValueError("当前屏与断点不一致，请恢复断点卡片顺序后重试")
                    checkpoint = (offset + page, json.dumps(cards))
                fresh = {}
                for kind, key, fields in rows:
                    if (kind, key) in seen and seen[kind, key] != fields:
                        raise ValueError("同一单号内容冲突，已停止")
                    fresh[kind, key] = fields
                if fresh:
                    # Overlap alone cannot establish a known boundary.
                    if chats == "fast" and fresh.keys() <= known and fresh.keys() - seen.keys():
                        streak += 1
                    else:
                        streak = 0
                    count += self.save(fresh, checkpoint)
                    seen.update(fresh)
                progress = f"去重后 {len(seen)} 条 · 新增或更新 {count} 条"
                self.status = f"第 {offset + page} 屏 · {progress}"
                if streak == 2:
                    break
            if fast and page and (streak == 2 or (page < pages and not self.stop.is_set())):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("DELETE FROM fast_checkpoint")
            reason = (
                "已停止"
                if self.stop.is_set()
                else "连续两屏均为已缓存卡片，增量扫描结束"
                if streak == 2
                else "达到本批上限"
                if page == pages
                else "列表不再移动"
            )
            self.status = f"{reason} · {page} 屏 · 去重后 {len(seen)} 条 · 新增或更新 {count} 条"
        except ValueError as exc:
            self.status = f"{exc} · 已保留 {len(seen)} 条"
        except Exception:
            self.status = f"读取中断，已保留 {len(seen)} 条"
        finally:
            self.lock.release()

    def poll(self):
        while not self.stop.is_set():
            reports = []
            for source in [False, True] if self.phone else [False]:
                if self.stop.is_set():
                    break
                try:
                    self.collect(source)
                    reports.append(self.status)
                except ValueError as exc:
                    reports.append(str(exc))
                except Exception:
                    reports.append("同步失败，请检查本地缓存")
            self.status = " · ".join(reports)
            self.stop.wait(60)

    def lookup(self, fields):
        from scripts.phone_sales import lookup

        if not self.lock.acquire(False):
            raise ValueError("请等待当前扫描结束")
        try:
            kind, key, data = lookup(fields)
            self.save({(kind, key): data})
            self.status = "已补查一笔，单号已存到订单列表"
        finally:
            self.lock.release()
        return self.handle("sync_inbox")

    def handle(self, action):
        modes = {"sync_fast": "fast", "sync_fast_resume": "resume", "sync_fast_full": "full"}
        if action == "sync_history":
            pages = read_pages(history=True)
            if len(pages) != 1 or pages[0]["path"] != "/im":
                raise ValueError("请只打开一个已选中会话的闲鱼 Edge 消息页")
            records = {}
            for kind, key, fields in messages(pages[0]["rows"], history=True):
                if fields[1] in ("我的回复", "对方消息"):
                    records[kind, key] = fields
            if not records:
                raise ValueError("未识别到正文，请检查 Edge 已打开的会话")
            changed = self.save(records)
            self.status = f"已打开会话 · 可识别正文 {len(records)} 条，新增 {changed} 条"
        elif action in (*modes, "sync_orders_pages", "sync_chat_pages", "sync_all_orders"):
            if self.worker and self.worker.is_alive():
                raise ValueError("请先停止当前同步")
            self.stop.clear()
            self.paging = True
            self.status = "正在识别手机列表…"
            self.worker = threading.Thread(
                target=self.batch,
                args=(
                    modes.get(action, action == "sync_chat_pages"),
                    500 if action in (*modes, "sync_all_orders") else 5,
                ),
                daemon=True,
            )
            self.worker.start()
        elif action in ("sync_scan", "sync_phone"):
            self.collect(action == "sync_phone")
        elif action in ("sync_start", "sync_both"):
            if not self.worker or not self.worker.is_alive():
                self.paging = False
                self.phone = action == "sync_both"
                self.stop.clear()
                self.worker = threading.Thread(target=self.poll, daemon=True)
                self.worker.start()
        elif action == "sync_stop":
            self.stop.set()
            if self.worker:
                self.worker.join(26)
        # A worker finishing during this read still needs one final UI refresh.
        alive = bool(self.worker and self.worker.is_alive())
        entries = []
        checkpoint = None
        if self.path.exists():
            with closing(sqlite3.connect(self.path)) as db:
                checkpoint = self.checkpoint(db)
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='inbox'").fetchone():
                    for kind, payload in db.execute(
                        "SELECT kind,payload FROM inbox ORDER BY updated DESC"
                    ):
                        entries.append({"kind": kind, "fields": json.loads(payload)})
        out = io.StringIO()
        writer = csv.writer(out, delimiter="\t", lineterminator="\n")
        writer.writerow(HEADER)
        writer.writerows([e["fields"] for e in entries if e["kind"] == "订单"][:500])
        return {
            "entries": entries,
            "checkpoint": checkpoint,
            "text": out.getvalue(),
            "status": self.status,
            "phone": self.phone,
            "paging": self.paging and alive,
            "running": alive and not self.stop.is_set(),
        }
