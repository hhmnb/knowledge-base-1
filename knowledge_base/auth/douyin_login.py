"""抖音扫码登录（Edge 浏览器持久化，一次登录永久有效）"""
import time
from pathlib import Path
from knowledge_base.core.config import VAULT
from knowledge_base.core.utils import log

def douyin_login():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("❌ 请先安装 Playwright: pip install playwright && playwright install chromium")
        return

    user_data_dir = VAULT / "playwright_profile"
    user_data_dir.mkdir(parents=True, exist_ok=True)

    log("🚀 正在启动 Edge 浏览器，请在浏览器中扫码登录...")
    print("\n⏳ 请在弹出的 Edge 窗口中完成抖音登录（扫码或手机验证）")
    print("   登录成功后，请手动关闭浏览器窗口。\n")

    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(user_data_dir),
                headless=False,
                channel="msedge",          # 使用系统 Edge
                viewport={"width": 390, "height": 844},
                user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15",
            )
            page = context.new_page()
            page.goto("https://www.douyin.com", wait_until="domcontentloaded", timeout=30000)

            try:
                page.wait_for_selector('[data-e2e="user-avatar"], .avatar, .publish-btn, [class*="avatar"]', timeout=120000)
                log("✅ 检测到登录成功")
            except:
                log("⚠️ 未检测到登录成功标志，但可能已登录")

            print("🎉 登录已完成，请关闭浏览器窗口。")
            page.wait_for_event("close", timeout=0)
        log("Edge 浏览器已关闭，登录信息已保存。")
        print("✅ 抖音登录状态已保存，下次无需重复登录。")
    except Exception as e:
        log(f"❌ 登录过程出错: {e}")