# C:\Users\Administrator\Desktop\知识库工具\knowledge_base\collectors\__init__.py
"""
采集模块入口（智能分流加固版）
集成：网页抓取、视频解析、播单提取、主页爬取、全网搜索
修复：支持从混合文本中提取URL，自动解析抖音短链接
"""
import re
from .webpage import run_fetch, run_local, msn_auto
from .video import run_download, batch_process, run_batch_download
from .playlist import run_playlist
from .scraper import scrape_user_profile, scrape_by_search


def auto_process(text: str):
    from knowledge_base.core.utils import detect_url_type, log, extract_url

    # 0. 从混合文本中提取真正的 URL（支持“文案+链接”的分享格式）
    clean_url = extract_url(text)

    # 1. 优先检测抖音博主主页链接
    if "douyin.com/user/" in clean_url or "douyin.com/share/user/" in clean_url:
        log("🧭 智能分流：检测到【抖音博主主页】，启动全量主页爬取...")
        scrape_user_profile(user_url=clean_url, title_keywords=None, max_scroll=10)
        return

    # 2. 若无有效链接则视为自定义关键词搜索
    if not clean_url.startswith("http://") and not clean_url.startswith("https://"):
        log("🔍 智能分流：检测到输入为【自定义关键词】，启动全网自动化搜索爬取...")
        scrape_by_search(search_keyword=text, max_pages=5)
        return

    # 3. 常规链接处理
    url_type = detect_url_type(clean_url)

    if url_type == "douyin":
        real_url = clean_url

        # 抖音短链接解析（v.douyin.com → 完整视频页链接）
        if "v.douyin.com" in clean_url:
            log("🔗 检测到短链接，正在解析真实视频地址...")
            from playwright.sync_api import sync_playwright
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(
                        headless=True,
                        args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
                    )
                    try:
                        context = browser.new_context()
                        page = context.new_page()
                        page.goto(clean_url, wait_until="domcontentloaded", timeout=15000)
                        # 等待页面重定向到包含 /video/ 或 modal_id=
                        page.wait_for_function(
                            "window.location.href.includes('/video/') || window.location.href.includes('modal_id=')",
                            timeout=8000
                        )
                        real_url = page.url
                        # 兜底：从页面源码提取 video id
                        if "/video/" not in real_url:
                            match = re.search(r'/video/(\d+)', page.content())
                            if match:
                                real_url = f"https://www.douyin.com/video/{match.group(1)}"
                        log(f"✅ 解析成功: {real_url}")
                    except Exception as e:
                        log(f"⚠️ 短链接重定向失败: {e}，尝试使用原始短链接")
                    finally:
                        context.close()
                        browser.close()
            except Exception as e:
                log(f"❌ 短链接解析异常: {e}")

        # 使用真实链接进行下载
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            log("🌐 启动单视频独立浏览器实例...")
            browser = p.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
            )
            try:
                run_download(browser, real_url)
            finally:
                browser.close()
    else:
        # 普通网页抓取
        run_fetch(clean_url)