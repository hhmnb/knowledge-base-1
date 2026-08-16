"""批量爬取：列表页提取所有子链接并抓取"""
import re, requests as req
from urllib.parse import urljoin
from bs4 import BeautifulSoup
from knowledge_base.core.utils import log
from knowledge_base.collectors.webpage import run_fetch

def batch_fetch(list_url: str, selector="a", max_links=10):
    """从列表页提取链接并批量调用 run_fetch"""
    log(f"📋 批量爬取列表页: {list_url}")
    try:
        resp = req.get(list_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
        links = []
        for a in soup.select(selector):
            href = a.get("href")
            if href and not href.startswith("#") and not href.startswith("javascript"):
                full_url = urljoin(list_url, href)
                if full_url.startswith("http"):
                    links.append(full_url)
        # 去重并限制数量
        links = list(dict.fromkeys(links))[:max_links]
        log(f"找到 {len(links)} 个链接，开始逐篇抓取...")
        for i, url in enumerate(links, 1):
            log(f"[{i}/{len(links)}] {url}")
            run_fetch(url, download_media=True)
    except Exception as e:
        log(f"批量爬取失败: {e}")