"""从 Edge 浏览器导出 MSN 的 Cookie 为 Netscape 格式"""
import browser_cookie3
from pathlib import Path

OUTPUT = Path("C:/Users/Administrator/Desktop/MyNotes/cookies.txt")
DOMAINS = [".msn.cn", ".msn.com"]

def main():
    try:
        # 加载 Edge 中所有 Cookie
        cj = browser_cookie3.edge()
        if not cj:
            print("❌ 未找到 Edge Cookie，请确保 Edge 已安装且登录过 MSN。")
            return

        # 筛选 MSN 相关 Cookie
        msn_cookies = [c for c in cj if any(domain in (c.domain or "") for domain in DOMAINS)]
        if not msn_cookies:
            print("❌ 未找到 MSN 的 Cookie，请在 Edge 中登录 MSN 后重试。")
            return

        # 保存为 Netscape 格式
        lines = ["# Netscape HTTP Cookie File", "# Extracted from Edge by browser-cookie3"]
        for cookie in msn_cookies:
            domain = cookie.domain
            if not domain:
                continue
            if not domain.startswith('.'):
                domain = '.' + domain
            flag = "TRUE" if domain.startswith('.') else "FALSE"
            path = cookie.path or "/"
            secure = "TRUE" if cookie.secure else "FALSE"
            exp = str(cookie.expires) if cookie.expires else "0"
            lines.append(f"{domain}\t{flag}\t{path}\t{secure}\t{exp}\t{cookie.name}\t{cookie.value}")

        OUTPUT.write_text("\n".join(lines), encoding="utf-8")
        print(f"✅ 成功导出 {len(msn_cookies)} 条 MSN Cookie 到 {OUTPUT}")
    except Exception as e:
        print(f"❌ 导出失败：{e}")

if __name__ == "__main__":
    main()