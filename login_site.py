"""通用登录脚本：为任意网站保存登录状态到 playwright_profile"""
from pathlib import Path
from playwright.sync_api import sync_playwright

VAULT = Path("C:/Users/Administrator/Desktop/MyNotes")
PROFILE = VAULT / "playwright_profile"

def main():
    url = input("请输入要登录的网站地址（如 https://www.msn.cn）: ").strip()
    if not url.startswith("http"):
        print("❌ 无效 URL")
        return

    print(f"🚀 正在打开 {url}，请在弹出的浏览器中完成登录...")
    print("   登录成功后，请手动关闭浏览器窗口。\n")

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE),
            headless=False,         # 可见窗口
            channel="msedge",       # 使用 Edge
            viewport={"width": 1440, "height": 900},
        )
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=30000)

        # 等待用户手动登录并关闭窗口
        print("⏳ 等待浏览器关闭...")
        page.wait_for_event("close", timeout=0)  # 一直等到窗口关闭
    print("✅ 登录状态已保存到 playwright_profile")
    print("   现在可以直接抓取该网站的内容了，例如：")
    print(f'   python kb.py fetch "{url}/某篇文章"')

if __name__ == "__main__":
    main()