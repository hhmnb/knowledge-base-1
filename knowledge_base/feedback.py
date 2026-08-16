"""反爬数据反馈分析模块"""
import json, time, threading
from pathlib import Path
from knowledge_base.core.config import VAULT

FEEDBACK_FILE = VAULT / "antispider_feedback.jsonl"
_lock = threading.Lock()

def record(url: str, method: str, result: str, details: dict = None):
    """记录一次下载/抓取尝试的反馈数据（追加到 JSONL 文件）"""
    entry = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "url": url,
        "method": method,
        "result": result,
        "details": details or {}
    }
    with _lock:
        with open(FEEDBACK_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def analyze():
    """分析反馈数据，返回统计摘要"""
    if not FEEDBACK_FILE.exists():
        return {"total": 0, "by_result": {}, "by_method": {}, "recent_failures": []}

    entries = []
    try:
        with open(FEEDBACK_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    entries.append(json.loads(line))
    except:
        pass

    total = len(entries)
    by_result = {}
    by_method = {}
    recent = []

    for e in entries:
        by_result[e["result"]] = by_result.get(e["result"], 0) + 1
        by_method[e["method"]] = by_method.get(e["method"], 0) + 1
        if e["result"] != "success":
            recent.append(e)

    recent = recent[-20:]

    return {
        "total": total,
        "by_result": by_result,
        "by_method": by_method,
        "recent_failures": recent
    }

def clear():
    """清空反馈文件"""
    FEEDBACK_FILE.unlink(missing_ok=True)