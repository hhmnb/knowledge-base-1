"""
核心配置：路径、常量、API 读取
"""
import json
import os
from pathlib import Path

VAULT = Path(__file__).parent.parent.parent 
CONFIG = VAULT / "config.json"

PLACEHOLDER_TAGS = {
    "大类/子类", "分类/子类",
    "格式大类/子类", "格式为大类/子类", "格式是大类/子类",
    "格式要求分类/子类", "category/subcategory",
}
TARGET_TAG_COUNT = 4
WHITELIST_FILE = VAULT / "tag_whitelist.json"

def get_api_key() -> str:
    try:
        cfg = json.loads(CONFIG.read_text("utf-8"))
        return cfg.get("ai", {}).get("openai", {}).get("api_key", "")
    except Exception:
        return ""

def get_api_base() -> str:
    try:
        cfg = json.loads(CONFIG.read_text("utf-8"))
        return cfg.get("ai", {}).get("openai", {}).get("base_url", "https://api.deepseek.com")
    except Exception:
        return "https://api.deepseek.com"

def get_api_model() -> str:
    try:
        cfg = json.loads(CONFIG.read_text("utf-8"))
        return cfg.get("ai", {}).get("openai", {}).get("model", "deepseek-v4-flash")
    except Exception:
        return "deepseek-v4-flash"

def has_api() -> bool:
    return bool(get_api_key())