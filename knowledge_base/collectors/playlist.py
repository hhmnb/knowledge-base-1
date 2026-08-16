"""抖音用户主页爬虫：有头浏览器 + 网络监听（全量尝试，统一去重）"""
import re, json, time, random
from pathlib import Path
from knowledge_base.core.config import VAULT
from knowledge_base.core.utils import log, extract_url
from knowledge_base.core.dedup import db            # 统一去重数据库
from playwright.sync_api import sync_playwright

INBOX_DIR = VAULT / "_inbox"

# -------------------- 去重（数据库优先 + 文件兜底） --------------------
def _get_all_note_sources() -> set:
    """扫描 _inbox 下所有 md 文件，提取 source URL（仅兜底时调用）"""
    sources = set()
    if not INBOX_DIR.exists():
        return sources
    for f in INBOX_DIR.glob("*.md"):
        try:
            text = f.read_text(encoding="utf-8")
            m = re.search(r'^source:\s*["\']?(https?://[^\s"\']+)', text, re.MULTILINE)
            if m:
                sources.add(m.group(1))
        except:
            continue
    return sources

def _is_processed(url: str) -> bool:
    # 1. 先查数据库
    if db.is_completed(url):
        return True
    # 2. 兜底扫描文件（兼容旧笔记）
    if url in _get_all_note_sources():
        db.add(url, status="done")   # 同步到数据库
        return True
    return False

def _mark_processed(url: str, title: str = ""):
    """标记主页已处理（写标记文件并同步数据库）"""
    safe_title = re.sub(r'[\\/*?:"<>|]', "", title)[:40] or "抖音主页"
    filename = f"{time.strftime('%Y-%m-%d')}-{safe_title}.md".replace(" ", "_")
    note_path = INBOX_DIR / filename
    note_path.parent.mkdir(parents=True, exist_ok=True)
    frontmatter = f'---\nsource: "{url}"\nsource_domain: "profile"\ndate: "{time.strftime("%Y-%m-%d %H:%M:%S")}"\ntags: []\n---\n'
    note_path.write_text(frontmatter + f"\n# {title}\n\n> 博主主页：{url}\n", encoding="utf-8")
    log(f"📝 已标记主页: {note_path.relative_to(VAULT)}")
    # 同步数据库
    db.add(url, status="done")

def _extract_sec_uid(url_or_text: str) -> str | None:
    match = re.search(r'/user/([A-Za-z0-9_-]+)', url_or_text)
    if match:
        return match.group(1)
    if not url_or_text.startswith("http"):
        url_or_text = extract_url(url_or_text) or url_or_text
    if not url_or_text.startswith("http"):
        return None
    try:
        import requests as req
        resp = req.get(url_or_text, headers={"User-Agent": "Mozilla/5.0"}, timeout=10, allow_redirects=True)
        final_url = resp.url
        match = re.search(r'/user/([A-Za-z0-9_-]+)', final_url)
        if match:
            return match.group(1)
    except:
        pass
    return None

def _full_auto_scroll(sec_uid: str, user_data_dir: Path) -> list:
    """有头浏览器 + 极慢滚动 + 网络监听"""
    log("🖥️ 启动有头浏览器，极慢滚动模拟真人...")
    video_ids = set()
    api_calls = 0
    last_has_more = True
    stagnant_count = 0

    def on_response(response):
        nonlocal api_calls, last_has_more, stagnant_count
        if "/aweme/v1/web/aweme/post/" in response.url and response.status == 200:
            try:
                data = response.json()
                aweme_list = data.get("aweme_list") or []
                new_videos = 0
                for item in aweme_list:
                    if item.get("aweme_id"):
                        video_ids.add(str(item["aweme_id"]))
                        new_videos += 1
                api_calls += 1
                last_has_more = data.get("has_more") == 1
                log(f"  📡 API #{api_calls}: +{new_videos} 视频, has_more={last_has_more}")
                stagnant_count = 0 if new_videos > 0 else stagnant_count + 1
            except:
                pass

    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(user_data_dir),
                headless=False,          # 有头模式
                channel="msedge",
                viewport={"width": 1280, "height": 720},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36 Edg/149.0.0.0"
            )
            page = context.new_page()
            page.on("response", on_response)
            page.goto(f"https://www.douyin.com/user/{sec_uid}", wait_until="domcontentloaded", timeout=30000)
            time.sleep(5)

            for txt in ['我接受', '接受', '同意']:
                try:
                    btn = page.locator(f"button:has-text('{txt}')").first
                    if btn.is_visible():
                        btn.click()
                        time.sleep(2)
                        break
                except:
                    continue

            for i in range(300):
                page.mouse.wheel(0, 100)
                time.sleep(random.uniform(1.5, 2.5))
                if not last_has_more or stagnant_count >= 10:
                    log("  🏁 所有视频已加载或连续无新数据，停止滚动")
                    break
                if i % 30 == 0:
                    log(f"  已滚动 {i+1} 次，当前收集到 {len(video_ids)} 个视频")

            time.sleep(10)

            dom_links = page.evaluate("""() => {
                const links = document.querySelectorAll('a[href*="/video/"]');
                const urls = new Set();
                links.forEach(a => {
                    const match = a.href.match(/(https:\\/\\/www\\.douyin\\.com\\/video\\/\\d+)/);
                    if (match) urls.add(match[1]);
                });
                return [...urls];
            }""")
            for l in dom_links:
                vid = l.split("/")[-1]
                video_ids.add(vid)

            page.remove_listener("response", on_response)
            context.close()
    except Exception as e:
        log(f"有头浏览器异常: {e}")
        return []

    links = [f"https://www.douyin.com/video/{vid}" for vid in video_ids]
    log(f"✅ 全自动共获取 {len(links)} 个视频链接")
    return links

def run_playlist(url_or_text: str):
    log(f"爬取主页/频道: {url_or_text}")
    sec_uid = _extract_sec_uid(url_or_text)
    if not sec_uid:
        log("❌ 无法识别用户 ID")
        return
    profile_url = f"https://www.douyin.com/user/{sec_uid}"
    if _is_processed(profile_url):
        log("⏭️ 该主页已爬取过，跳过")
        return
    user_data_dir = VAULT / "playwright_profile"
    if not user_data_dir.exists():
        log("❌ 未找到登录配置，请先运行 kb.py login 扫码登录抖音")
        return
    links = _full_auto_scroll(sec_uid, user_data_dir)
    if not links:
        return
    out_file = VAULT / "playlist_links.json"
    existing = []
    if out_file.exists():
        try:
            existing = json.loads(out_file.read_text(encoding="utf-8"))
        except:
            pass
    all_links = list(set(existing + links))
    out_file.write_text(json.dumps(all_links, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"✅ 共 {len(all_links)} 个视频链接，已保存到 {out_file}")
    _mark_processed(profile_url, title=sec_uid)

def _fetch_video_links(url_or_text: str) -> list:
    sec_uid = _extract_sec_uid(url_or_text)
    if not sec_uid:
        return []
    user_data_dir = VAULT / "playwright_profile"
    if not user_data_dir.exists():
        log("❌ 未找到登录配置，请先运行 kb.py login 扫码登录抖音")
        return []
    return _full_auto_scroll(sec_uid, user_data_dir)