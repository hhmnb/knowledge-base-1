"""全库笔记关联：为每篇笔记自动添加相关链接"""
import re
from collections import defaultdict
from pathlib import Path
from knowledge_base.core.config import VAULT
from knowledge_base.core.utils import log

def run_link():
    notes_dir = VAULT / "笔记"
    if not notes_dir.exists():
        print("⚠️ 笔记目录不存在")
        return

    # 读取所有笔记的标题和标签
    note_map = {}   # file_stem -> {"title": str, "tags": set, "content": str}
    for f in notes_dir.glob("*.md"):
        content = f.read_text(encoding="utf-8")
        title_m = re.search(r'^title:\s*"([^"]+)"', content, re.MULTILINE)
        tags_m = re.search(r'^tags:\s*\[([^\]]*)\]', content, re.MULTILINE)
        title = title_m.group(1) if title_m else f.stem
        tags = set()
        if tags_m:
            raw_tags = re.findall(r'[\w\U00004e00-\U00009fff]+(?:/[\w\U00004e00-\U00009fff]+)+', tags_m.group(1))
            tags = {t.strip() for t in raw_tags}
        note_map[f.stem] = {"title": title, "tags": tags, "content": content, "file": f}

    stems = list(note_map.keys())
    linked_count = 0

    for i, s1 in enumerate(stems):
        f1 = note_map[s1]["file"]
        content1 = note_map[s1]["content"]
        # 已经存在的链接
        existing_links = set(re.findall(r'\[\[([^\]]+)\]\]', content1))

        for s2 in stems[i+1:]:
            if s2 in existing_links:
                continue
            # 简单关联：如果标题中有相同关键词，或标签交集 > 0
            tags1 = note_map[s1]["tags"]
            tags2 = note_map[s2]["tags"]
            if len(tags1 & tags2) > 0 or (note_map[s2]["title"] in note_map[s1]["title"]):
                # 互相添加链接
                link2 = f"[[{note_map[s2]['title']}]]"
                link1 = f"[[{note_map[s1]['title']}]]"
                # 在笔记末尾添加
                if link2 not in content1:
                    content1 = content1.rstrip() + f"\n\n> 相关：{link2}\n"
                    note_map[s1]["content"] = content1  # 更新，避免重复添加
                    f1.write_text(content1, encoding="utf-8")
                c2 = note_map[s2]["content"]
                if link1 not in c2:
                    c2 = c2.rstrip() + f"\n\n> 相关：{link1}\n"
                    note_map[s2]["content"] = c2
                    note_map[s2]["file"].write_text(c2, encoding="utf-8")
                linked_count += 1
                log(f"关联: {note_map[s1]['title']} ↔ {note_map[s2]['title']}")

    print(f"✅ 完成，建立 {linked_count} 对关联")