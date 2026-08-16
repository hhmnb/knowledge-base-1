"""从已登录的Edge浏览器导出抖音Cookie及关键请求头"""
import json, time
from pathlib import Path
from playwright.sync_api import sync_playwright

VAULT = Path("C:/Users/Administrator/Desktop/MyNotes")
OUTPUT_FILE = VAULT / "douyin_headers.json"

def main():
    print("正在启动Edge浏览器，请在打开的窗口中登录抖音（如已登录可忽略）...")
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(VAULT / "playwright_profile"),
            headless=False,
            channel="msedge",
            viewport={"width": 1440, "height": 900},
        )
        page = context.new_page()
        try:
            page.goto("https://www.douyin.com", wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            print(f"页面加载超时，但可能已部分加载: {e}")
        print("请在浏览器中完成登录（如果尚未登录），然后关闭该浏览器窗口。")
        # 等待用户关闭窗口
        page.wait_for_event("close", timeout=0)
        # 此时 context 已关闭，需要重新获取 cookies ？但 context 已关闭无法再获取
        # 因此我们需要在关闭前获取 cookies
        # 重新设计：等待用户手动关闭窗口前，我们使用 input 暂停脚本
        # 改为用户按回车后提取 cookies
        input("登录完成后，请按回车键继续...")
        cookies = context.cookies()
        # 提取 ua 和 sec-ch-ua
        ua = page.evaluate("() => navigator.userAgent")
        sec_ch_ua = page.evaluate("""() => {
            const brands = navigator.userAgentData?.brands;
            if (brands) {
                return brands.map(b => `${b.brand};v="${b.version}"`).join(', ');
            }
            return '';
        }""")
        headers = {
            "User-Agent": ua,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": "https://www.douyin.com/",
            "sec-ch-ua": sec_ch_ua,
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
        }
        cookie_dict = {c["name"]: c["value"] for c in cookies if c.get("name") and c.get("value")}
        OUTPUT_FILE.write_text(json.dumps({
            "cookies": cookie_dict,
            "headers": headers,
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S")
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"✅ 凭证已保存至 {OUTPUT_FILE}")
        context.close()

if __name__ == "__main__":
    main()