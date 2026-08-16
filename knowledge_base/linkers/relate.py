"""标签精准关联（至少 N 个相同标签才建 [[链接]]）"""
import re
from pathlib import Path
from knowledge_base.core.config import VAULT, CONFIG, get_api_key, has_api
from knowledge_base.core.utils import log

def run_relate(dry_run=True, min_shared=3):
    notes_dir = VAULT / "笔记"
    files = sorted(notes_dir.glob("*.md"))

    note_tags = {}
    note_content = {}

    for f in files:
        content = f.read_text(encoding="utf-8")
        m = re.search(r'^tags:\s*\[([^\]]*)\]', content, re.MULTILINE)
        if not m:
            continue
        raw = m.group(1).strip()
        if not raw:
            continue
        tags = set(t for t in re.findall(r'[\w\U00004e00-\U00009fff]+(?:/[\w\U00004e00-\U00009fff]+)+', raw))
        if len(tags) < 3:
            continue
        note_tags[f.name] = tags
        note_content[f.name] = content

    names = list(note_tags.keys())
    total_pairs = 0
    linked_pairs = []

    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            n1, n2 = names[i], names[j]
            shared = note_tags[n1] & note_tags[n2]
            if len(shared) >= min_shared:
                total_pairs += 1
                linked_pairs.append((n1, n2, shared))

    print(f"\n{'='*50}")
    print(f"  标签精准关联（≥{min_shared}个相同标签才建链）")
    print(f"{'='*50}")
    print(f"  扫描 {len(note_tags)} 篇笔记（含≥3个标签）")
    print(f"  找到 {total_pairs} 对关联\n")

    if total_pairs == 0:
        print("  📭 没有笔记达到3个相同标签的关联条件")
        return 0

    linked_pairs.sort(key=lambda x: -len(x[2]))
    for n1, n2, shared in linked_pairs[:30]:
        shared_str = ", ".join(sorted(shared)[:3])
        suffix = "..." if len(shared) > 3 else ""
        print(f"  🔗 [{len(shared)}个共有] {n1[:30]} ↔ {n2[:30]}")
        print(f"     共有: {shared_str}{suffix}")

    if total_pairs > 30:
        print(f"  ... 还有 {total_pairs - 30} 对\n")

    if dry_run:
        print(f"  运行: kb.py relate --apply  实际写入 [[链接]]")
        return 0

    written = 0
    for n1, n2, _ in linked_pairs:
        link1 = f"[[{n2.replace('.md','')}]]"
        link2 = f"[[{n1.replace('.md','')}]]"
        c1 = note_content[n1]
        c2 = note_content[n2]
        if link1 in c1 and link2 in c2:
            continue
        changed = False
        if link1 not in c1:
            c1 = c1.rstrip() + f"\n\n> 关联：{link1}\n"
            changed = True
        if link2 not in c2:
            c2 = c2.rstrip() + f"\n\n> 关联：{link2}\n"
            changed = True
        if changed:
            (notes_dir / n1).write_text(c1, encoding="utf-8")
            (notes_dir / n2).write_text(c2, encoding="utf-8")
            note_content[n1] = c1
            note_content[n2] = c2
            written += 1

    print(f"  ✅ 已建立 {written} 对双向链接")
    return written