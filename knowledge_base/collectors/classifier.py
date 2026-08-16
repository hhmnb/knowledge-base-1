"""自动分类器：基于 config.json 中的分类映射"""
import re, json
from pathlib import Path
from knowledge_base.core.config import VAULT

CATEGORY_CONFIG = VAULT / "category_mapping.json"

def get_all_categories():
    """返回所有分类路径列表，如 ['认知/心理学', '技术/AI']"""
    if CATEGORY_CONFIG.exists():
        mapping = json.loads(CATEGORY_CONFIG.read_text(encoding="utf-8"))
        return list(mapping.values())
    # 默认示例
    return ["_inbox"]

def get_all_layers():
    """返回层级结构 {层级: [子分类列表]}，暂不实现"""
    return {"默认": []}

def auto_categorize(content: str, title: str = "", source: str = "") -> str:
    """根据关键词匹配分类，需在 category_mapping.json 中配置"""
    if not CATEGORY_CONFIG.exists():
        return "_inbox"
    mapping = json.loads(CATEGORY_CONFIG.read_text(encoding="utf-8"))
    for keyword, cat in mapping.items():
        if keyword.lower() in content.lower() or keyword.lower() in title.lower():
            return cat
    return "_inbox"