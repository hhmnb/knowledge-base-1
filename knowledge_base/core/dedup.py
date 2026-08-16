"""网址库去重模块：URL规范化、短链还原、失败重试机制（P0+P1 完整版）"""
import json
import threading
import time
from pathlib import Path
from urllib.parse import urlparse, urlunparse, parse_qs, urlencode
from functools import lru_cache

import requests
from knowledge_base.core.config import VAULT
from knowledge_base.core.utils import log

DB_FILE = VAULT / "url_database.json"
_lock = threading.Lock()

# ---------- 需要移除的跟踪参数 ----------
TRACKING_PARAMS = {
    'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content',
    'ocid', 'cvid', 'ei', 'spm', 'from', 'source', 'refer', 'ref',
    'share_id', 'share_token', 'track_id', 'session_id'
}

# ---------- 需要还原的短域名列表 ----------
SHORT_DOMAINS = {
    'v.douyin.com',
    't.cn',
    'dwz.cn',
    'suo.im',
    'short.url',
}

# 请求头，模拟正常浏览器避免被拒
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
}

# ---------- 失败重试冷却期（秒） ----------
COOLDOWN_SECONDS = 7 * 24 * 3600  # 7 天

def _clean_params(url: str) -> str:
    """移除URL中无意义的跟踪参数，保留路径和片段"""
    parsed = urlparse(url)
    if not parsed.query:
        return url
    qs = parse_qs(parsed.query, keep_blank_values=True)
    clean_qs = {k: v for k, v in qs.items() if k.lower() not in TRACKING_PARAMS}
    new_query = urlencode(clean_qs, doseq=True) if clean_qs else ''
    return urlunparse((
        parsed.scheme,
        parsed.netloc,
        parsed.path,
        parsed.params,
        new_query,
        parsed.fragment
    ))

@lru_cache(maxsize=512)
def _resolve_short_url(url: str) -> str:
    """
    尝试将短链接还原为最终长链接。
    仅对在 SHORT_DOMAINS 中的域名发起 HEAD 请求，失败时返回原链接。
    """
    try:
        domain = urlparse(url).netloc.lower()
        if domain not in SHORT_DOMAINS:
            return url
        resp = requests.head(url, headers=HEADERS, allow_redirects=True, timeout=5)
        if resp.status_code < 400 and resp.url != url:
            log(f"🔗 短链还原: {url} → {resp.url}")
            return resp.url
    except Exception as e:
        log(f"⚠️ 短链还原失败 {url}: {e}")
    return url

def _normalize(url: str) -> str:
    """
    URL 规范化流程：
    1. 若域名为短链，先还原为长链
    2. 对长链进行参数清洗
    """
    resolved = _resolve_short_url(url)
    clean = _clean_params(resolved)
    return clean

def _parse_time(time_str: str) -> float | None:
    """将 ISO 时间字符串转为 UTC 时间戳，失败返回 None"""
    try:
        return time.mktime(time.strptime(time_str, "%Y-%m-%dT%H:%M:%S"))
    except:
        return None

class URLDatabase:
    def __init__(self):
        self._data: dict = {}          # 规范化url -> entry
        self._load()

    def _load(self):
        """从文件加载数据库，建立内存索引"""
        if DB_FILE.exists():
            try:
                raw = json.loads(DB_FILE.read_text(encoding="utf-8"))
                entries = raw.get("entries", [])
                self._data = {entry["url"]: entry for entry in entries}
            except:
                self._data = {}
        else:
            self._data = {}

    def _save_internal(self):
        """实际写入文件（调用此方法时已持有锁）"""
        try:
            entries = list(self._data.values())
            content = json.dumps({"version": 2, "entries": entries}, ensure_ascii=False, indent=2)
            tmp_file = DB_FILE.with_suffix('.tmp')
            tmp_file.write_text(content, encoding="utf-8")
            tmp_file.replace(DB_FILE)
        except Exception as e:
            log(f"⚠️ 网址库保存失败: {e}")

    # ---------- 核心查询（自动规范化输入）----------
    def exists(self, url: str) -> bool:
        norm = _normalize(url)
        return norm in self._data

    def is_completed(self, url: str) -> bool:
        """
        判断 URL 是否已处理完毕（不应再尝试）。
        - done / skip：永远视为完成。
        - failed：如果距离上次失败超过冷却期，则视为未完成（可重试），否则视为完成（暂不重试）。
        """
        norm = _normalize(url)
        entry = self._data.get(norm)
        if entry is None:
            return False
        status = entry.get("status")
        if status in ("done", "skip"):
            return True
        if status == "failed":
            # 获取失败时间戳（优先用 failed_at，否则用 last_processed）
            fail_time_str = entry.get("failed_at") or entry.get("last_processed")
            if not fail_time_str:
                # 没有时间记录，保守认为仍不可重试
                return True
            fail_ts = _parse_time(fail_time_str)
            if fail_ts is None:
                return True
            now_ts = time.time()
            if now_ts - fail_ts >= COOLDOWN_SECONDS:
                # 冷却期已过，可以重试
                return False
            else:
                # 还在冷却期内，不可重试
                return True
        # 其他状态（如 pending）视为未完成
        return False

    def get_entry(self, url: str) -> dict | None:
        norm = _normalize(url)
        return self._data.get(norm)

    def search(self, keyword: str) -> list:
        results = []
        keyword_lower = keyword.lower()
        for entry in self._data.values():
            if keyword_lower in entry["url"].lower() or \
               (entry.get("original_url") and keyword_lower in entry["original_url"].lower()):
                results.append(entry)
        return results

    # ---------- 增删改（线程安全，内部规范化）----------
    def add(self, url: str, category: str = "", source: str = "", tags: list = None,
            title: str = "", status: str = "pending"):
        norm_url = _normalize(url)
        now_str = time.strftime("%Y-%m-%dT%H:%M:%S")
        entry = {
            "url": norm_url,
            "original_url": url,
            "category": category,
            "status": status,
            "added_at": now_str,
            "last_processed": "",
            "source": source,
            "tags": tags or [],
            "title": title,
        }
        # 如果初始状态即为 failed，记录失败时间
        if status == "failed":
            entry["failed_at"] = now_str
        with _lock:
            self._data[norm_url] = entry
            self._save_internal()
        return entry

    def update(self, url: str, **kwargs):
        norm_url = _normalize(url)
        with _lock:
            if norm_url in self._data:
                entry = self._data[norm_url]
                # 更新时间戳
                kwargs["last_processed"] = time.strftime("%Y-%m-%dT%H:%M:%S")

                # 如果新状态为 failed，设置 failed_at
                if kwargs.get("status") == "failed":
                    kwargs["failed_at"] = kwargs["last_processed"]
                # 如果状态从 failed 变为 done/skip 等，清除 failed_at
                elif "status" in kwargs and entry.get("status") == "failed" and kwargs["status"] != "failed":
                    kwargs["failed_at"] = ""  # 清空

                entry.update(kwargs)
                self._save_internal()
                return True
        return False

    def remove(self, url: str):
        norm_url = _normalize(url)
        with _lock:
            if norm_url in self._data:
                del self._data[norm_url]
                self._save_internal()
                return True
        return False

    def list_entries(self, category=None, status=None, source=None) -> list:
        results = []
        for entry in self._data.values():
            if category and entry.get("category") != category:
                continue
            if status and entry.get("status") != status:
                continue
            if source and entry.get("source") != source:
                continue
            results.append(entry)
        return results

    def clear(self):
        with _lock:
            self._data.clear()
            self._save_internal()

# 全局实例
db = URLDatabase()

# ================== 采集模块使用的快捷函数（完全兼容原有调用）==================

def is_processed(url: str) -> bool:
    """采集前判断：返回 True 表示已处理（跳过），False 表示需要处理（含可重试的失败）"""
    return db.is_completed(url)

def mark_processed(url: str, category: str = "", source: str = "", status: str = "done", title: str = ""):
    """
    标记 URL 处理结果。
    - 默认 status='done' 表示成功。
    - 采集失败时调用方应传入 status='failed'，系统会自动记录失败时间并启用冷却重试。
    """
    if db.exists(url):       # exists 内部已规范化
        db.update(url, status=status, title=title)
    else:
        db.add(url, category=category, source=source, status=status, title=title)
    log(f"📌 标记完成: {url} -> {status}")