"""交互式登录抖音并导出完整的 Cookie 为 Netscape 格式"""
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

VAULT = Path("C:/Users/Administrator/Desktop/MyNotes")
OUTPUT = VAULT / "cookies.txt"

def main():
    print("🚀 正在启动 Edge 浏览器...")
    print("👉 请在浏览器中手动登录抖音（扫码或手机验证）。")
    print("   登录成功后，回到这里按 Enter 键继续...\n")

    with sync_playwright() as p:
        browser = p.chromium.launch_persistent_context(
            user_data_dir=str(VAULT / "playwright_profile"),
            headless=False,               # 可见窗口
            channel="msedge",
            viewport={"width": 1440, "height": 900},
        )
        page = browser.new_page()
        page.goto("https://www.douyin.com", wait_until="domcontentloaded", timeout=30000)

        input("\n✅ 登录完成后，请按 Enter 键继续...\n")

        cookies = browser.cookies()
        browser.close()

        if not cookies:
            print("❌ 未获取到任何 Cookie，请确认已登录。")
            return

        lines = ["# Netscape HTTP Cookie File", "# Interactive login export"]
        for c in cookies:
            domain = c.get("domain", "")
            if not domain:
                continue
            if not domain.startswith("."):
                domain = "." + domain
            flag = "TRUE" if domain.startswith(".") else "FALSE"
            path = c.get("path", "/")
            secure = "TRUE" if c.get("secure") else "FALSE"
            exp = str(int(c.get("expires", 0))) if c.get("expires") else "0"
            name = c.get("name", "")
            value = c.get("value", "")
            if name and value:
                lines.append(f"{domain}\t{flag}\t{path}\t{secure}\t{exp}\t{name}\t{value}")

        OUTPUT.write_text("\n".join(lines), encoding="utf-8")
        print(f"🎉 成功导出 {len(cookies)} 条完整 Cookie 到 {OUTPUT}")
        print("现在可以使用「下载视频文件」功能了。")

if __name__ == "__main__":
    main()