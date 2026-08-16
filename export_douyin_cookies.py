"""从持久化配置中提取 Cookie，若失败请运行 login_and_export_cookies.py"""
from pathlib import Path

VAULT = Path("C:/Users/Administrator/Desktop/MyNotes")
OUTPUT = VAULT / "cookies.txt"
PROFILE = VAULT / "playwright_profile"

def main():
    if not PROFILE.exists():
        print("❌ 未找到 playwright_profile 目录，请先使用「抖音登录」按钮或运行 login_and_export_cookies.py。")
        return

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("❌ Playwright 未安装，请执行：pip install playwright && python -m playwright install chromium")
        return

    print("正在从持久化配置中提取 Cookie ...")
    try:
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE),
                headless=True,
                channel="msedge",
                viewport={"width": 1440, "height": 900},
            )
            page = context.new_page()
            page.goto("https://www.douyin.com", wait_until="domcontentloaded", timeout=15000)
            page.wait_for_timeout(1000)
            cookies = context.cookies()
            context.close()
    except Exception as e:
        print(f"❌ 提取失败：{e}")
        print("请改用交互式脚本：python login_and_export_cookies.py")
        return

    if not cookies:
        print("❌ 未获取到 Cookie，请确认已登录过抖音。")
        return

    lines = ["# Netscape HTTP Cookie File", "# Extracted from Playwright profile"]
    for c in cookies:
        domain = c.get("domain", "")
        if not domain:
            continue
        if not domain.startswith("."):
            domain = "." + domain
        flag = "TRUE" if domain.startswith(".") else "FALSE"
        path = c.get("path", "/")
        secure = "TRUE" if c.get("secure") else "FALSE"
        exp = "0"
        name = c.get("name", "")
        value = c.get("value", "")
        if name and value:
            lines.append(f"{domain}\t{flag}\t{path}\t{secure}\t{exp}\t{name}\t{value}")

    OUTPUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"✅ 成功导出 {len(cookies)} 条 Cookie 到 {OUTPUT}")
    print("现在可以使用「下载视频文件」了。")

if __name__ == "__main__":
    main()