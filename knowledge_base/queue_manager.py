"""持久化队列管理 (SQLite) + 崩溃恢复 + 并发锁 + 绝对去重 + 重试 + 任务类型自动匹配"""
import sqlite3
import time
import os
import sys
import json
from pathlib import Path
from datetime import datetime, timedelta
from contextlib import contextmanager

from knowledge_base.core.config import VAULT
from knowledge_base.core.utils import log

# ------------------------------------------------------------
# 路径与常量
# ------------------------------------------------------------
DB_FILE = VAULT / ".queue.db"
LOCK_FILE = VAULT / ".queue.lock"          # 文件锁，保证单消费者
TIMEOUT_MINUTES = 10                       # 超时重制 running 任务的时间阈值

# ------------------------------------------------------------
# URL → 任务类型自动匹配规则
# ------------------------------------------------------------
URL_PATTERNS = [
    ("douyin.com", "video"),
    ("tiktok.com", "video"),
    ("youtube.com/playlist", "playlist"),
    ("bilibili.com/video", "playlist"),
    ("/playlist", "playlist"),
    ("/channel/", "scraper"),
    ("/user/", "scraper"),
    ("weixin.qq.com", "webpage"),
    ("mp.weixin.qq.com", "webpage"),
]

def guess_task_type(url):
    """根据 URL 特征自动判断任务类型"""
    url_lower = url.lower()
    for keyword, task_type in URL_PATTERNS:
        if keyword in url_lower:
            return task_type
    return "fetch"

# ------------------------------------------------------------
# 数据库连接管理
# ------------------------------------------------------------
@contextmanager
def _get_conn():
    conn = sqlite3.connect(str(DB_FILE))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()

def _init_db(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_type TEXT NOT NULL DEFAULT 'fetch',
            payload TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            retries INTEGER DEFAULT 0,
            max_retries INTEGER DEFAULT 3,
            result TEXT,
            created_at TEXT DEFAULT (datetime('now','localtime')),
            updated_at TEXT DEFAULT (datetime('now','localtime'))
        )
    """)
    conn.commit()

# ------------------------------------------------------------
# 并发控制
# ------------------------------------------------------------
def _acquire_lock():
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_RDWR)
        os.close(fd)
        return True
    except FileExistsError:
        return False

def _release_lock():
    try:
        os.remove(LOCK_FILE)
    except FileNotFoundError:
        pass

# ------------------------------------------------------------
# 崩溃恢复
# ------------------------------------------------------------
def _recover_stale_tasks():
    with _get_conn() as conn:
        cutoff = (datetime.now() - timedelta(minutes=TIMEOUT_MINUTES)).strftime('%Y-%m-%d %H:%M:%S')
        cur = conn.execute("""
            UPDATE tasks SET status='pending', updated_at=datetime('now','localtime')
            WHERE status='running' AND updated_at < ?
        """, (cutoff,))
        if cur.rowcount > 0:
            log(f"♻️ 恢复 {cur.rowcount} 个超时任务")

# ------------------------------------------------------------
# 任务分发处理器
# ------------------------------------------------------------
def _default_handler(task_type, payload):
    if task_type == "fetch":
        from knowledge_base.collectors.webpage import fetch
        return fetch(payload)
    elif task_type == "video":
        from knowledge_base.collectors.video import download_and_transcribe
        return download_and_transcribe(payload)
    elif task_type == "playlist":
        from knowledge_base.collectors.playlist import extract_playlist
        return extract_playlist(payload)
    elif task_type == "scraper":
        from knowledge_base.collectors.scraper import scrape_user
        return scrape_user(payload)
    else:
        log(f"⚠️ 未知任务类型 {task_type}，降级为 fetch")
        from knowledge_base.collectors.webpage import fetch
        return fetch(payload)

# ------------------------------------------------------------
# 核心命令
# ------------------------------------------------------------
def run_queue(args):
    if not args:
        print("queue 子命令: add / list [--all] / start / clear / reset / recover")
        return

    subcmd = args[0]

    # --- 添加任务（绝对去重 + 自动类型识别） ---
    if subcmd == "add":
        raw_urls = [u for u in args[1:] if u.startswith('http')]
        if not raw_urls:
            print("⚠️ 没有有效的 URL")
            return
        # 本次输入也去重（保持顺序）
        urls = list(dict.fromkeys(raw_urls))

        with _get_conn() as conn:
            _init_db(conn)
            added, skipped = 0, 0
            for url in urls:
                # 绝对去重：只要库里有相同 URL 就跳过，不管什么状态
                existing = conn.execute(
                    "SELECT id FROM tasks WHERE payload = ?", (url,)
                ).fetchone()
                if existing:
                    skipped += 1
                    continue

                task_type = guess_task_type(url)
                conn.execute(
                    "INSERT INTO tasks (task_type, payload) VALUES (?, ?)",
                    (task_type, url)
                )
                added += 1
            conn.commit()

        if skipped > 0:
            print(f"📥 新增 {added} 个任务，跳过 {skipped} 个重复（URL 已存在）")
        else:
            print(f"📥 已添加 {added} 个任务")

    # --- 列出任务（默认去重集合，--all 显示全部） ---
    elif subcmd == "list":
        show_all = "--all" in args
        with _get_conn() as conn:
            _init_db(conn)
            if show_all:
                rows = conn.execute("SELECT * FROM tasks ORDER BY id").fetchall()
            else:
                # 默认去重：按 payload 分组，取每个 URL 的最新一条（最大 id）
                rows = conn.execute("""
                    SELECT *, MAX(id) as max_id FROM tasks
                    GROUP BY payload
                    ORDER BY max_id DESC
                """).fetchall()

        if not rows:
            print("📭 队列为空")
            return

        status_map = {"pending":"⏳","running":"▶","done":"✅","failed":"❌"}
        type_map = {
            "fetch": "🌐网页", "video": "🎬视频",
            "playlist": "📋播单", "scraper": "👤博主"
        }
        counts = {"pending":0,"running":0,"done":0,"failed":0}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1

        label = "全部" if show_all else "去重"
        print(f"\n📋 任务队列 ({len(rows)} 个{label}):")
        print(f"  ⏳{counts['pending']} ▶{counts['running']} ✅{counts['done']} ❌{counts['failed']}")
        for r in rows[:20]:
            icon = status_map.get(r["status"], "⏳")
            t = type_map.get(r["task_type"], r["task_type"])
            print(f"  {icon} [{r['id']}] {t} {r['payload'][:60]}")

    # --- 启动消费者 ---
    elif subcmd == "start":
        if not _acquire_lock():
            print("⚠️ 已有消费者在运行，请稍后再试")
            return
        try:
            _recover_stale_tasks()

            with _get_conn() as conn:
                _init_db(conn)
                tasks = conn.execute("""
                    SELECT * FROM tasks
                    WHERE status='pending' AND retries < max_retries
                    ORDER BY id
                """).fetchall()

            if not tasks:
                print("📭 无待处理任务")
                return

            print(f"🚀 开始处理 {len(tasks)} 个任务")
            for task in tasks:
                with _get_conn() as conn:
                    conn.execute(
                        "UPDATE tasks SET status='running', updated_at=datetime('now','localtime') WHERE id=?",
                        (task["id"],)
                    )
                    conn.commit()

                success = False
                for attempt in range(task["retries"] + 1, task["max_retries"] + 1):
                    try:
                        result_text = _default_handler(task["task_type"], task["payload"])
                        with _get_conn() as conn:
                            conn.execute(
                                "UPDATE tasks SET status='done', result=?, retries=?, updated_at=datetime('now','localtime') WHERE id=?",
                                (str(result_text)[:1000], attempt, task["id"])
                            )
                            conn.commit()
                        success = True
                        break
                    except Exception as e:
                        log(f"任务 {task['id']} 第{attempt}次失败: {e}")
                        time.sleep(2)

                if not success:
                    with _get_conn() as conn:
                        conn.execute(
                            "UPDATE tasks SET status='failed', retries=?, result='重试耗尽', updated_at=datetime('now','localtime') WHERE id=?",
                            (task["max_retries"], task["id"])
                        )
                        conn.commit()
            print("✅ 本轮处理完毕")
        finally:
            _release_lock()

    # --- 手动恢复卡死任务 ---
    elif subcmd == "recover":
        _recover_stale_tasks()
        print("✅ 恢复检查完成")

    # --- 清理已完成/失败的任务 ---
    elif subcmd == "clear":
        with _get_conn() as conn:
            _init_db(conn)
            conn.execute("DELETE FROM tasks WHERE status IN ('done','failed')")
            conn.commit()
        print("🧹 已清理已完成/失败的任务")

    # --- 重置整个队列 ---
    elif subcmd == "reset":
        with _get_conn() as conn:
            _init_db(conn)
            conn.execute("DELETE FROM tasks")
            conn.commit()
        print("🔄 队列已清空")

    else:
        print("未知子命令，可用: add / list [--all] / start / clear / reset / recover")