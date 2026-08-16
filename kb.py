#!/usr/bin/env python3
"""
kb.py — 知识引擎 3.0（精简版：纯采集-存储管道）
已移除 analyzers / fixers 依赖，专注 URL 去重与内容采集
"""
import argparse, sys, json
from knowledge_base.collectors import (
    run_fetch, run_playlist, run_download, auto_process,
    run_local, msn_auto, batch_process, run_batch_download
)
from knowledge_base.feedback import analyze as analyze_feedback, clear as clear_feedback
from knowledge_base.core.dedup import db   # 去重数据库实例


def _urls_cmd(args, parsed_args):
    """处理 kb.py urls 子命令"""
    if not args:
        print("子命令: list / check / search / remove / clear")
        return
    sub = args[0]
    if sub == "list":
        category = getattr(parsed_args, 'category', None)
        status = getattr(parsed_args, 'status', None)
        source = getattr(parsed_args, 'source', None)
        entries = db.list_entries(category=category, status=status, source=source)
        if not entries:
            print("📭 网址库为空")
            return
        for e in entries[:50]:
            print(f"{e['url'][:70]:<70} | {e.get('category',''):<10} | {e.get('status',''):<8} | {e.get('source',''):<8}")
        if len(entries) > 50:
            print(f"... 还有 {len(entries)-50} 条")
    elif sub == "check":
        if len(args) < 2:
            print("需要 URL")
            return
        url = args[1]
        entry = db.get_entry(url)
        if entry:
            print(json.dumps(entry, ensure_ascii=False, indent=2))
        else:
            print("❌ 未找到该网址")
    elif sub == "search":
        if len(args) < 2:
            print("需要关键词")
            return
        kw = args[1]
        results = db.search(kw)
        if not results:
            print(f"🔍 未找到包含 '{kw}' 的网址")
        else:
            for r in results:
                print(f"{r['url'][:70]:<70} | {r.get('category',''):<10} | {r.get('status',''):<8}")
    elif sub == "remove":
        if len(args) < 2:
            print("需要 URL 或 sec_uid")
            return
        if db.remove(args[1]):
            print("✅ 已删除")
        else:
            print("❌ 未找到")
    elif sub == "clear":
        db.clear()
        print("🗑️ 网址库已清空")
    else:
        print("未知子命令")


def _download_cmd(args):
    """处理 kb.py download 命令，支持混合文案和短链接"""
    if not args:
        print("需要视频链接或分享文案")
        return

    from knowledge_base.core.utils import extract_url, log
    from knowledge_base.collectors.video import run_download
    import re

    text = " ".join(args)
    clean_url = extract_url(text)

    if not clean_url.startswith("http"):
        log("❌ 未检测到有效链接")
        return

    # 抖音短链接先解析
    if "v.douyin.com" in clean_url:
        from playwright.sync_api import sync_playwright
        log("🔗 检测到短链接，解析真实地址...")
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
                    page.wait_for_function(
                        "window.location.href.includes('/video/') || window.location.href.includes('modal_id=')",
                        timeout=8000
                    )
                    real_url = page.url
                    if "/video/" not in real_url:
                        match = re.search(r'/video/(\d+)', page.content())
                        if match:
                            real_url = f"https://www.douyin.com/video/{match.group(1)}"
                    log(f"✅ 真实地址: {real_url}")
                except Exception as e:
                    log(f"⚠️ 短链接解析失败: {e}，尝试用原链接下载")
                    real_url = clean_url
                finally:
                    context.close()
                    browser.close()
        except Exception as e:
            log(f"❌ 浏览器启动失败: {e}")
            return
    else:
        real_url = clean_url

    # 启动浏览器进行下载
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"]
        )
        try:
            run_download(browser, real_url, title_hint=None)
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description="📚 知识引擎 3.0")
    parser.add_argument("command", nargs="?", default="status")
    parser.add_argument("args", nargs="*")
    parser.add_argument("--apply", action="store_true", help="实际执行修改")
    parser.add_argument("--limit", type=int, default=0, help="限制处理数量")
    parser.add_argument("--dynamic", action="store_true", help="强制动态渲染")
    parser.add_argument("--deep", action="store_true", help="启用深度标签模式（已弃用）")
    args = parser.parse_args()
    cmd = args.command
    extra = args.args

    routes = {
        "batch":         lambda: batch_process(" ".join(extra)) if extra else print("需要博主主页链接"),
        "download_all":  lambda: run_batch_download(),
        "msn":           lambda: msn_auto(" ".join(extra)) if extra else print("需要MSN文章链接"),
        "local":         lambda: run_local(extra[0]) if extra else print("需要文件名，例如 kb.py local msn.html"),
        "fetch":         lambda: run_fetch(" ".join(extra), dynamic=args.dynamic) if extra else print("需要URL"),
        "profile":       lambda: run_playlist(" ".join(extra)) if extra else print("需要URL"),
        "download":      lambda: _download_cmd(extra),
        "analyze":       lambda: _show_analysis(),
        "analyze-clear": lambda: clear_feedback() or print("反馈数据已清空"),
        "urls":          lambda: _urls_cmd(extra, args),
    }

    func = routes.get(cmd)
    if func:
        func()
    else:
        # 未命中固定路由，假设是博主主页URL或搜索关键词
        full_input = " ".join([cmd] + extra) if extra else cmd
        auto_process(full_input)
    return 0


def _show_analysis():
    stats = analyze_feedback()
    if stats["total"] == 0:
        print("📭 暂无反馈数据")
        return
    print(f"📊 反爬数据统计（共 {stats['total']} 次尝试）")
    print("失败原因分布：")
    for k, v in stats["by_result"].items():
        print(f"  {k}: {v} 次")
    print("\n最近失败记录：")
    for item in stats["recent_failures"][:5]:
        print(f"  {item['timestamp']} | {item['url'][:50]} | {item['result']} | 方法: {item['method']}")
    print(f"\n💡 运行 kb.py analyze-clear 可清空所有记录")


if __name__ == "__main__":
    sys.exit(main())