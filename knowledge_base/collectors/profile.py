"""通用频道/主页爬虫 (提取所有视频链接)"""
import json, subprocess, sys
from pathlib import Path
from knowledge_base.core.config import VAULT

def run_playlist(url: str):
    print(f"📡 爬取主页/频道: {url}")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "yt_dlp", "--flat-playlist", "--dump-json", url],
            capture_output=True, text=True, timeout=60
        )
        if result.returncode != 0:
            print(f"❌ 失败: {result.stderr.strip()}")
            return
        lines = result.stdout.strip().split('\n')
        urls = []
        for line in lines:
            if not line: continue
            try:
                info = json.loads(line)
                u = info.get("webpage_url") or info.get("url") or f"https://www.youtube.com/watch?v={info['id']}"
                urls.append(u)
            except: pass
        urls = list(dict.fromkeys(urls))
        out = VAULT / "playlist_links.json"
        out.write_text(json.dumps(urls, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"✅ 共 {len(urls)} 个视频链接，已保存到 {out}")
        if urls:
            print(f"💡 批量入库: python kb.py queue add {' '.join(urls[:3])} ...")
    except FileNotFoundError:
        print("❌ 请先安装 yt-dlp: pip install yt-dlp")
    except Exception as e:
        print(f"❌ 异常: {e}")