# knowledge_base/core/utils.py
import re
import sys
import io
from datetime import datetime, timezone, timedelta


def _ensure_utf8_stdout():
    """按需设置 stdout 为 UTF-8（仅当需要打印时调用，避免全局副作用）"""
    if not hasattr(sys.stdout, 'buffer'):
        return
    if sys.stdout.encoding and sys.stdout.encoding.upper() not in ("UTF-8", "UTF8"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")


def now_s() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")


def now_d() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")


def detect_url_type(url: str) -> str:
    """识别链接平台类型，目前支持 douyin 和 web"""
    if any(k in url for k in ("douyin.com", "v.douyin.com", "iesdouyin.com")):
        return "douyin"
    return "web"


def extract_url(text: str) -> str:
    """
    从混合文本中提取第一个完整 http/https 链接，若无则返回原文本。
    精确截断末尾常见标点，避免误删合法字符。
    """
    # 匹配以 http 或 https 开头，后跟非空白字符，并以空白或字符串结尾前的合理边界结束
    match = re.search(r'(https?://\S+?)(?=[.,;!?]?(?:\s|$))', text)
    if match:
        return match.group(1)
    # 兜底：如果没找到，尝试简单匹配
    simple = re.search(r'https?://\S+', text)
    return simple.group(0).rstrip('.,;!?') if simple else text


def log(msg: str):
    """统一日志打印，自动处理 Windows 下的 emoji 编码问题"""
    _ensure_utf8_stdout()
    print(f"  {msg}")