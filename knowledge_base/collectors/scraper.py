"""
抖音主页及全网搜索抓取器 (Playwright 自动化加固版)
纯 URL 列表版本，抓取阶段自动跳过已处理视频
"""
import re
import json
import time
from playwright.sync_api import sync_playwright
from knowledge_base.core.utils import log
from knowledge_base.core.config import VAULT
from knowledge_base.core.dedup import db

INBOX_DIR = VAULT / "_inbox"
LINBOX_FILE = VAULT / "playlist_links.json"

def _get_all_note_sources() -> set:
    """扫描 _inbox 下所有 md 文件，提取 source URL"""
    sources = set()
    if not INBOX_DIR.exists():
        return sources
    for f in INBOX_DIR.glob("*.md"):
        try:
            text = f.read_text(encoding="utf-8")
            m = re.search(r'^source:\s*["\']?(https?://[^\s"\']+)', text, re.MULTILINE)
            if m:
                url = m.group(1)
                sources.add(url)
                vid = re.search(r'/video/(\d+)', url)
                if vid:
                    sources.add(f"https://www.douyin.com/video/{vid.group(1)}")
        except:
            continue
    return sources

def _is_already_processed(url: str) -> bool:
    """检查视频是否已经成功处理（已生成笔记）"""
    # 检查数据库
    if db.is_completed(url):
        return True
    # 检查 _inbox 中的笔记
    if url in _get_all_note_sources():
        return True
    return False

def _load_existing_links() -> list:
    """读取已有的链接列表"""
    if LINBOX_FILE.exists():
        try:
            data = json.loads(LINBOX_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception as e:
            log(f"⚠️ 读取已有 json 失败: {e}，将创建新列表")
    return []

def _save_links(new_urls: list):
    """保存并合并新抓取的链接，排重"""
    existing = _load_existing_links()
    existing_set = set(existing)
    added_count = 0
    for url in new_urls:
        if url not in existing_set:
            existing.append(url)
            existing_set.add(url)
            added_count += 1
    LINBOX_FILE.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"💾 成功向 playlist_links.json 追加更新了 {added_count} 个新视频任务（当前总计: {len(existing)} 个）")

def _extract_clean_url(href: str) -> str:
    """从 href 提取干净的完整 URL"""
    full_url = href if href.startswith("http") else f"https://www.douyin.com{href}"
    return re.sub(r'\?.*$', '', full_url)

# ==================== 功能一：博主主页爬取 ====================
def scrape_user_profile(user_url: str, max_scroll: int = 20):
    log(f"🚀 启动博主主页抓取: {user_url}")
    collected_urls = set()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(viewport={"width": 1280, "height": 800}, user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        page = context.new_page()
        
        try:
            page.goto(user_url, wait_until="domcontentloaded", timeout=40000)
            time.sleep(5)

            for i in range(max_scroll):
                log(f"📜 正在向下滚动加载主页视频... ({i+1}/{max_scroll})")
                page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
                time.sleep(2)

                links = page.locator("a[href*='/video/']").all()
                for link in links:
                    try:
                        href = link.get_attribute("href")
                        if not href:
                            continue
                        clean_url = _extract_clean_url(href)
                        if not _is_already_processed(clean_url):
                            collected_urls.add(clean_url)
                    except:
                        continue

            # 统计过滤掉的已处理视频数
            total_found = len(collected_urls)  # 这里实际是未处理的数量，无法统计总数，可以忽略
            log(f"✨ 页面滚动采集完毕。共抓取到未处理视频链接: {len(collected_urls)} 个")
            if collected_urls:
                _save_links(list(collected_urls))

        finally:
            browser.close()

# ==================== 功能二：全网自定义关键词搜索爬取 ====================
def scrape_by_search(search_keyword: str, max_pages: int = 5):
    log(f"🔍 启动全网关键词搜索抓取: [{search_keyword}]")
    search_url = f"https://www.douyin.com/search/{search_keyword}?type=video"
    collected_urls = set()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, args=["--disable-blink-features=AutomationControlled"])
        context = browser.new_context(viewport={"width": 1280, "height": 800}, user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
        page = context.new_page()
        
        try:
            page.goto(search_url, wait_until="domcontentloaded", timeout=40000)
            time.sleep(5)

            for i in range(max_pages):
                log(f"📜 正在下滚加载搜索结果... ({i+1}/{max_pages})")
                page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
                time.sleep(2.5)

                links = page.locator("a[href*='/video/']").all()
                for link in links:
                    try:
                        href = link.get_attribute("href")
                        if not href:
                            continue
                        clean_url = _extract_clean_url(href)
                        if not _is_already_processed(clean_url):
                            collected_urls.add(clean_url)
                    except:
                        continue

            log(f"✨ 搜索采集完毕。共抓取到未处理视频链接: {len(collected_urls)} 个")
            if collected_urls:
                _save_links(list(collected_urls))

        finally:
            browser.close()

if __name__ == "__main__":
    scrape_by_search(search_keyword="大模型底层原理", max_pages=8)