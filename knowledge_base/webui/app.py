"""
知识引擎 3.0 桌面控制台（精简版：纯采集-存储管道）
- 统计优化、错误日志纯内存、主页批量智能分流
- **新增后台并行流水线**：下载任务可动态监控列表，与爬取任务同时运行
- 处理待处理列表：可随时启动/停止动态监控下载
- 文件锁保护：避免并发读写 playlist_links.json 冲突
- **爬取链接实时显示在任务面板**，但不会自动下载
- 修复任务面板进度实时更新问题（竞态条件 / 批量进度日志）
- **下载成功后自动从任务文件中移除已完成链接**，防止列表无限膨胀，支持断点续传
"""
import sys, os, io, re, json, traceback, threading, time
from collections import deque
from contextlib import redirect_stdout
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

from knowledge_base.collectors.scraper import scrape_user_profile, scrape_by_search
from knowledge_base.collectors.webpage import run_fetch
from knowledge_base.collectors.video import run_download, _is_processed
from knowledge_base.core.utils import extract_url as core_extract_url

def detect_url_type(url):
    if not url: return "unknown"
    if "douyin.com" in url and ("/video/" in url or "v.douyin.com" in url): return "douyin"
    if "msn.com" in url or "msn.cn" in url: return "msn"
    if url.startswith("http"): return "webpage"
    return "unknown"

def auto_process(url: str, log_callback=print):
    clean_url = core_extract_url(url)
    if "douyin.com/user/" in clean_url or "douyin.com/share/user/" in clean_url:
        log_callback("🧭 智能分流：检测到【抖音博主主页】...")
        scrape_user_profile(user_url=clean_url, title_keywords=None, max_scroll=10)
        return
    if not clean_url.startswith("http://") and not clean_url.startswith("https://"):
        log_callback("🔍 智能分流：自定义关键词搜索...")
        scrape_by_search(search_keyword=url, max_pages=5)
        return
    url_type = detect_url_type(clean_url)
    log_callback(f"检测到 [{url_type}] 类型链接")
    if url_type == "douyin":
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
            run_download(browser, clean_url)
            browser.close()
    else:
        run_fetch(clean_url)

try:
    import tkinter as tk
    from tkinter import ttk, messagebox, simpledialog, scrolledtext
except Exception as e:
    print(f"导入错误: {e}")
    sys.exit(1)

class TaskPanel(tk.Frame):
    def __init__(self, parent, **kwargs):
        super().__init__(parent, **kwargs)
        self.configure(bg=parent.cget("bg"))
        self.tasks = {}
        self.summary_var = tk.StringVar(value="📋 任务总数: 0 | 已完成: 0 失败: 0 跳过: 0 | 剩余: 0")
        tk.Label(self, textvariable=self.summary_var, bg=self.cget("bg"), fg="white", font=("微软雅黑", 9, "bold")).pack(fill="x", pady=(2, 4))
        self.canvas = tk.Canvas(self, bg=self.cget("bg"), highlightthickness=0)
        self.scrollbar = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.scrollable_frame = tk.Frame(self.canvas, bg=self.cget("bg"))
        self.scrollable_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.scrollable_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self.total = self.finished = self.failed = self.skipped = 0

    def _on_mousewheel(self, event): self.canvas.yview_scroll(int(-1*(event.delta/120)), "units")

    def add_task(self, url, title_hint=""):
        if url not in self.tasks:
            frame = tk.Frame(self.scrollable_frame, bg=self.cget("bg"))
            frame.pack(fill="x", pady=1)
            display_text = title_hint if title_hint else url[:60]
            tk.Label(frame, text=display_text, anchor="w", bg=self.cget("bg"), fg="white", width=40).pack(side="left", padx=5)
            label_status = tk.Label(frame, text="等待", bg=self.cget("bg"), fg="gray", width=12)
            label_status.pack(side="left", padx=5)
            self.tasks[url] = label_status
            self.total += 1
            self._update_summary()

    def update_status(self, url, status):
        if url not in self.tasks: return
        label = self.tasks[url]
        if status == "完成":
            label.master.destroy()
            del self.tasks[url]
            self.finished += 1
            self._update_summary()
            return
        color = "white"
        if status.startswith("失败"):
            color = "#f44336"
            self.failed += 1
        elif status == "跳过":
            color = "#ff9800"
            self.skipped += 1
        label.config(text=status, fg=color)
        label.update()
        self._update_summary()

    def _update_summary(self):
        remaining = len(self.tasks)
        self.summary_var.set(f"📋 任务总数: {self.total} | 已完成: {self.finished} 失败: {self.failed} 跳过: {self.skipped} | 剩余: {remaining}")

    def reset_counts(self):
        self.total = self.finished = self.failed = self.skipped = 0
        self._update_summary()
        for widget in self.scrollable_frame.winfo_children(): widget.destroy()
        self.tasks.clear()


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("知识库管理控制台")
        self.root.geometry("900x750")
        self.root.minsize(850, 650)
        self.themes = {
            'dark': {
                'bg':'#1a1d23','fg':'#e1e4e8','card_bg':'#21262b','btn_bg':'#2c3139',
                'btn_fg':'#e1e4e8','btn_hover_bg':'#3a3f48','btn_hover_fg':'#ffffff',
                'accent':'#8ab4f8','entry_bg':'#1a1d23','entry_fg':'#e1e4e8',
                'stats_card_bg':'#21262b','font_large':('微软雅黑',18,'bold'),
                'font_normal':('微软雅黑',9),'font_title':('微软雅黑',12,'bold'),
                'font_heading':('微软雅黑',10,'bold'),
            },
            'light': {
                'bg':'#f0f2f5','fg':'#24292f','card_bg':'#ffffff','btn_bg':'#ffffff',
                'btn_fg':'#24292f','btn_hover_bg':'#e8eaed','btn_hover_fg':'#000000',
                'accent':'#2f6fad','entry_bg':'#ffffff','entry_fg':'#24292f',
                'stats_card_bg':'#ffffff','font_large':('微软雅黑',18,'bold'),
                'font_normal':('微软雅黑',9),'font_title':('微软雅黑',12,'bold'),
                'font_heading':('微软雅黑',10,'bold'),
            }
        }
        self.current_theme = 'dark'
        self._capture_lock = threading.Lock()
        self._pending_updates = []
        self._update_scheduled = False
        self.error_buffer = deque(maxlen=200)
        # 分离的并发控制
        self.collecting = False
        self.downloading = False
        self.stop_download_event = threading.Event()
        self.download_thread = None
        # 文件锁，保护 playlist_links.json 的并发读写
        self.file_lock = threading.Lock()
        self.root.report_callback_exception = self._tk_exception_handler
        threading.excepthook = self._thread_exception_handler
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.apply_theme()
        self.build_ui()
        self.root.after(100, self.refresh_stats)
        self.root.after(200, self._flush_updates)

    def on_close(self): self.root.destroy(); os._exit(0)
    def apply_theme(self):
        t = self.themes[self.current_theme]
        for attr in t: setattr(self, attr, t[attr])

    def build_ui(self):
        for widget in self.root.winfo_children(): widget.destroy()
        self.root.configure(bg=self.bg)
        title_bar = tk.Frame(self.root, bg=self.bg)
        title_bar.pack(fill="x", padx=20, pady=(20,5))
        tk.Label(title_bar, text="知识库管理控制台", font=self.font_title, bg=self.bg, fg=self.fg).pack(side="left")
        theme_text = "☀️ 浅色模式" if self.current_theme == 'dark' else "🌙 深色模式"
        self.theme_btn = tk.Button(title_bar, text=theme_text, bg=self.btn_bg, fg=self.btn_fg,
                                   relief="flat", padx=14, pady=4, font=self.font_normal,
                                   command=self.toggle_theme, cursor="hand2",
                                   activebackground=self.btn_hover_bg, activeforeground=self.btn_hover_fg)
        self.theme_btn.pack(side="right")
        stats_frame = tk.Frame(self.root, bg=self.bg)
        stats_frame.pack(fill="x", padx=20, pady=(8,8))
        self.stats_vars = {"total": tk.StringVar(value="0"), "tagged": tk.StringVar(value="0"), "untagged": tk.StringVar(value="0")}
        icons = {"total":"📚","tagged":"🏷️","untagged":"📄"}
        for key in ["total","tagged","untagged"]:
            card = tk.Frame(stats_frame, bg=self.stats_card_bg, padx=18, pady=8)
            card.pack(side="left", padx=8)
            tk.Label(card, text=f"{icons[key]}  {['总笔记','有标签','无标签'][['total','tagged','untagged'].index(key)]}",
                     font=self.font_normal, bg=self.stats_card_bg, fg=self.fg).pack()
            tk.Label(card, textvariable=self.stats_vars[key], font=self.font_large, bg=self.stats_card_bg, fg=self.accent).pack()
        main_frame = tk.Frame(self.root, bg=self.bg)
        main_frame.pack(fill="both", expand=True, padx=20, pady=(0,20))
        left_frame = tk.Frame(main_frame, bg=self.bg, width=250)
        left_frame.pack(side="left", fill="y", padx=(0,12))
        left_frame.pack_propagate(False)
        task_card = tk.Frame(left_frame, bg=self.card_bg, padx=16, pady=12)
        task_card.pack(fill="x", pady=(0,10))
        tk.Label(task_card, text="数据采集与路由", font=self.font_heading, bg=self.card_bg, fg=self.fg).pack(anchor="w")
        self.create_button(task_card, "🔗 单个链接任务", self.single_url_task).pack(fill="x", pady=4)
        self.create_button(task_card, "🔍 全网关键词检索", self.global_search_task).pack(fill="x", pady=4)
        self.create_button(task_card, "👤 主页全量批量任务", self.batch_homepage_task).pack(fill="x", pady=4)
        self.create_button(task_card, "🎵 抖音关键词匹配采集", self.douyin_keyword_task).pack(fill="x", pady=4)
        sys_card = tk.Frame(left_frame, bg=self.card_bg, padx=16, pady=12)
        sys_card.pack(fill="x")
        tk.Label(sys_card, text="系统", font=self.font_heading, bg=self.card_bg, fg=self.fg).pack(anchor="w")
        self.pending_btn = self.create_button(sys_card, "📥 处理待处理列表", self.process_pending_list)
        self.pending_btn.pack(fill="x", pady=3)
        self.create_button(sys_card, "错误日志", self.show_error_log).pack(fill="x", pady=3)
        right_frame = tk.Frame(main_frame, bg=self.bg)
        right_frame.pack(side="left", fill="both", expand=True)
        self.notebook = ttk.Notebook(right_frame)
        self.notebook.pack(fill="both", expand=True)
        result_frame = tk.Frame(self.notebook, bg=self.card_bg)
        self.notebook.add(result_frame, text="输出结果")
        self.result_text = scrolledtext.ScrolledText(result_frame, bg=self.entry_bg, fg=self.entry_fg,
                                                     insertbackground=self.accent, relief="flat",
                                                     font=("Cascadia Mono",10), padx=12, pady=12,
                                                     borderwidth=0, highlightthickness=0)
        self.result_text.pack(fill="both", expand=True, pady=(8,0))
        tk.Button(result_frame, text="清空", bg=self.btn_bg, fg=self.btn_fg, relief="flat", padx=10,
                  command=lambda: self.clear_output("result")).pack(side="right", pady=5)
        log_frame = tk.Frame(self.notebook, bg=self.card_bg)
        self.notebook.add(log_frame, text="运行日志")
        self.task_panel = TaskPanel(log_frame, bg=self.card_bg)
        self.task_panel.pack(fill="x", padx=5, pady=(0,5))
        self.log_text = scrolledtext.ScrolledText(log_frame, bg=self.entry_bg, fg=self.entry_fg,
                                                  insertbackground=self.accent, relief="flat",
                                                  font=("Cascadia Mono",10), padx=12, pady=12,
                                                  borderwidth=0, highlightthickness=0)
        self.log_text.pack(fill="both", expand=True)
        tk.Button(log_frame, text="清空", bg=self.btn_bg, fg=self.btn_fg, relief="flat", padx=10,
                  command=lambda: self.clear_output("log")).pack(side="right", pady=5)

    def create_button(self, parent, text, command):
        return tk.Button(parent, text=text, bg=self.btn_bg, fg=self.btn_fg, relief="flat", padx=18, pady=8,
                         font=self.font_normal, command=command, cursor="hand2",
                         activebackground=self.btn_hover_bg, activeforeground=self.btn_hover_fg)

    def toggle_theme(self):
        self.current_theme = 'light' if self.current_theme == 'dark' else 'dark'
        self.apply_theme()
        self.build_ui()
        self.root.after(100, self.refresh_stats)

    # ---------- 日志与异常 ----------
    def _write_error_log(self, description, exc_info=None):
        try:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            lines = [f"=== {ts} | {description} ==="]
            if exc_info: lines.append("".join(traceback.format_exception(*exc_info)))
            else: lines.append(traceback.format_exc())
            self.error_buffer.append("\n".join(lines))
        except Exception: pass

    def show_error_log(self):
        if not self.error_buffer: self.safe_result("暂无错误记录"); return
        lines = []
        for entry in list(self.error_buffer)[-50:]: lines.extend(entry.splitlines())
        self.safe_result("\n".join(lines))

    def _tk_exception_handler(self, exc_type, exc_value, exc_tb):
        self._write_error_log("界面异常", (exc_type, exc_value, exc_tb))
        messagebox.showerror("界面异常", f"{exc_value}\n\n详情已记录到内存日志")

    def _thread_exception_handler(self, args):
        self._write_error_log("后台线程异常", (args.exc_type, args.exc_value, args.exc_traceback))
        self.root.after(0, lambda: messagebox.showerror("后台线程崩溃", f"{args.exc_value}\n\n详情已记录到内存日志"))

    def clear_output(self, target="log"):
        if target == "log": self.log_text.delete("1.0", tk.END)
        elif target == "result": self.result_text.delete("1.0", tk.END)

    def insert_separator(self, label=""): self.safe_log(f"─── {label} ───" if label else "─" * 40)

    def safe_log(self, msg): self.root.after(0, self._append_to_log, msg)
    def _append_to_log(self, msg):
        if not self.root.winfo_exists(): return
        self.log_text.insert(tk.END, msg + "\n")
        self.log_text.see(tk.END)

    def safe_result(self, msg): self.root.after(0, self._append_to_result, msg)
    def _append_to_result(self, msg):
        if not self.root.winfo_exists(): return
        self.result_text.insert(tk.END, msg + "\n")
        self.result_text.see(tk.END)

    def safe_update_task(self, url, status):
        self._pending_updates.append((url, status))
        if not self._update_scheduled:
            self._update_scheduled = True
            self.root.after(200, self._flush_updates)

    def _flush_updates(self):
        if not self.root.winfo_exists() or not self._pending_updates:
            self._update_scheduled = False; return
        batch = self._pending_updates[:]
        self._pending_updates.clear()
        for url, status in batch: self.task_panel.update_status(url, status)
        self._update_scheduled = False

    # ---------- 主线程同步添加任务（解决竞态） ----------
    def _add_tasks_to_panel_sync(self, tasks):
        """在主线程中批量添加任务到 TaskPanel，并等待完成。tasks: [(url, title_hint), ...]"""
        done_event = threading.Event()
        def _do_add():
            for video_url, title_hint in tasks:
                # 清理显示名称
                clean_title = re.sub(r'[\/:*?"<>|#\s,，.。!！\-_\+]', '', title_hint)[:25] if title_hint else "未命名"
                custom_name = f"{datetime.now().strftime('%Y-%m-%d')}-{clean_title}"
                self.task_panel.add_task(video_url, custom_name)
                # 直接调用同步更新，避免异步队列延迟
                self.task_panel.update_status(video_url, "等待")
            done_event.set()
        self.root.after(0, _do_add)
        done_event.wait()  # 阻塞直到添加完成

    def _run_and_capture(self, func, *args, **kwargs):
        f = io.StringIO()
        try:
            with self._capture_lock, redirect_stdout(f): result = func(*args, **kwargs)
        except Exception as e:
            err = traceback.format_exc()
            self.safe_log(f"❌ 捕获到异常: {e}")
            self.safe_log(err)
            self._write_error_log("_run_and_capture 异常", sys.exc_info())
            return None
        finally:
            captured = f.getvalue().strip()
            if captured: self.safe_log(captured)
        return result

    def _has_tags_or_keywords(self, content):
        normalized = re.sub(r'\*\*(tags|keywords)\*\*\s*[：:]', r'\1: ', content)
        normalized = re.sub(r'(tags|keywords)\s*[：:]', r'\1: ', normalized)
        if re.search(r'tags:\s*\S', normalized):
            if not re.search(r'tags:\s*\[\s*\]', normalized): return True
        if re.search(r'tags:\s*\n\s*-', normalized): return True
        if re.search(r'keywords:\s*\S', normalized):
            if not re.search(r'keywords:\s*\[\s*\]', normalized): return True
        if re.search(r'keywords:\s*\n\s*-', normalized): return True
        return False

    def refresh_stats(self):
        try:
            inbox = os.path.join(BASE_DIR, "_inbox")
            total = tagged = untagged = 0
            if os.path.exists(inbox):
                for fname in os.listdir(inbox):
                    if fname.endswith(".md"):
                        total += 1
                        fpath = os.path.join(inbox, fname)
                        try:
                            with open(fpath, encoding="utf-8") as f: content = f.read()
                            if self._has_tags_or_keywords(content): tagged += 1
                            else: untagged += 1
                        except: untagged += 1
            self.stats_vars["total"].set(str(total))
            self.stats_vars["tagged"].set(str(tagged))
            self.stats_vars["untagged"].set(str(untagged))
        except Exception as e: self.safe_log(f"统计错误: {e}")

    # ========== 文件清理辅助 ==========
    def _remove_from_file(self, url: str):
        """从 playlist_links.json 中安全移除指定 URL（已加锁）"""
        links_file = os.path.join(BASE_DIR, "playlist_links.json")
        try:
            with self.file_lock:
                if not os.path.exists(links_file):
                    return
                with open(links_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if not isinstance(data, list):
                    return
                new_data = []
                removed = False
                for item in data:
                    if isinstance(item, dict) and item.get("url") == url:
                        removed = True
                        continue
                    elif isinstance(item, str) and item == url:
                        removed = True
                        continue
                    new_data.append(item)
                if removed:
                    with open(links_file, 'w', encoding='utf-8') as f:
                        json.dump(new_data, f, ensure_ascii=False, indent=2)
                    self.safe_log(f"🧹 已从待处理列表移除: {url[:60]}...")
        except Exception as e:
            self.safe_log(f"⚠️ 清理链接文件失败: {e}")

    # ========== 单个链接任务 ==========
    def single_url_task(self):
        self.insert_separator("单个目标链接任务")
        raw_input = simpledialog.askstring("单个任务", "请输入要处理的单个视频或网页链接(http/https)，也可以粘贴抖音分享文案:")
        if not raw_input: return
        cleaned = re.sub(r'[\u200b-\u200f\uFEFF]', '', raw_input.strip())
        url = core_extract_url(cleaned)
        if not url or not url.startswith("http"):
            messagebox.showwarning("格式不正确", "未检测到有效的 http/https 链接，请检查输入。")
            return
        self.safe_log(f"🚀 启动单链接处理流程: {url[:50]}...")
        threading.Thread(target=self._process_single_url, args=(url,), daemon=True).start()

    def _process_single_url(self, url):
        try:
            url_type = detect_url_type(url)
            self.safe_log(f"检测到链接类型: [{url_type}]")
            if url_type == "douyin":
                from playwright.sync_api import sync_playwright
                import knowledge_base.collectors.video as video_mod
                original_log = video_mod.log
                video_mod.log = self.safe_log
                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
                    try: run_download(browser, url)
                    finally: browser.close(); video_mod.log = original_log
                self.safe_log("✅ 视频处理流程结束")
            else: self._run_and_capture(run_fetch, url)
            self.safe_result(f"✅ 单链接处理完成: {url[:50]}")
            self.root.after(500, self.refresh_stats)
        except Exception as e:
            self._write_error_log(f"单链接流任务失败: {url}")
            self.safe_log(f"❌ 失败: {e}")
            traceback.print_exc()

    # ========== 全网关键词检索 ==========
    def global_search_task(self):
        self.insert_separator("全网关键词检索任务")
        keyword = simpledialog.askstring("全网检索", "请输入您要全网搜索抓取的纯文本关键词:")
        if not keyword: return
        keyword = keyword.strip()
        self.safe_log(f"🔍 启动全网主动关键词搜索流，检索目标: {keyword}")
        threading.Thread(target=self._process_global_search, args=(keyword,), daemon=True).start()

    def _process_global_search(self, keyword):
        try:
            self._run_and_capture(scrape_by_search, search_keyword=keyword, max_pages=5)
            self.safe_result(f"✅ 全网关键词 [{keyword}] 检索采集完毕")
            self.root.after(500, self.refresh_stats)
        except Exception as e:
            self._write_error_log(f"全网检索任务失败: {keyword}")
            self.safe_log(f"❌ 全网检索异常: {e}")

    # ===================== 主页批量任务（智能分流） =====================
    def batch_homepage_task(self):
        if self.collecting:
            self.safe_log("⚠️ 已有主页爬取任务在运行，请等待完成")
            return

        self.insert_separator("主页批量任务")
        url = simpledialog.askstring("主页下载", "请输入抖音博主主页链接：\n例如：https://www.douyin.com/user/xxx")
        if not url: return
        url = url.strip()

        mode_choice = messagebox.askyesnocancel(
            "选择采集模式",
            "请选择博主主页的采集方式：\n\n【是 (Yes)】：关键词精准筛选爬取\n【否 (No)】：无差别全量爬取\n【取消】：放弃本次任务"
        )
        if mode_choice is None: return
        keyword_filter = None
        if mode_choice is True:
            keyword_filter = simpledialog.askstring("筛选设置", "请输入博主主页视频标题包含的【限制关键词】:")
            if not keyword_filter: self.safe_log("⚠️ 关键词为空，自动降级为无差别爬取模式")

        # 检查是否存在待处理列表
        links_file = os.path.join(BASE_DIR, "playlist_links.json")
        has_existing = False
        if os.path.exists(links_file):
            try:
                with self.file_lock:
                    with open(links_file, encoding="utf-8") as f:
                        data = json.load(f)
                if data and len(data) > 0: has_existing = True
            except: pass

        if has_existing:
            self.safe_log(f"👤 检测到已有待处理列表，将追加链接并加入任务面板（自动跳过已处理）...")
            self.collecting = True
            threading.Thread(target=self._collect_links_only, args=(url, keyword_filter), daemon=True).start()
        else:
            workers = simpledialog.askinteger("线程设置", "请输入并行下载线程数(1~5)：",
                                             initialvalue=2, minvalue=1, maxvalue=5)
            if not workers: workers = 2
            self.safe_log(f"👤 无待处理列表，将直接下载 (过滤词: {keyword_filter if keyword_filter else '无'}, 线程数: {workers})...")
            self.collecting = True
            threading.Thread(target=self._collect_and_download, args=(url, keyword_filter, workers), daemon=True).start()

    # ---------- 核心收集逻辑 ----------
    def _collect_links_internal(self, url, keyword_filter):
        """返回 new_tasks 列表，格式: [{"url": ..., "title": ...}]，失败返回 None"""
        import knowledge_base.collectors.playlist as playlist_mod
        original_playlist_log = playlist_mod.log if hasattr(playlist_mod, 'log') else print
        def filtered_playlist_log(msg):
            if not any(skip in msg for skip in ["已滚动", "📡 API", "🏁 所有视频"]):
                self.safe_log(f"[主页提取] {msg}")
        playlist_mod.log = filtered_playlist_log
        try:
            from knowledge_base.collectors.playlist import _fetch_video_links
            links = _fetch_video_links(url)
            if not links:
                self.safe_log("❌ 未能通过主页分析器获取到任何视频链接")
                return None
            new_tasks = []
            skipped = 0
            if isinstance(links[0], dict):
                for item in links:
                    desc_text = item.get("desc", "")
                    if keyword_filter and keyword_filter not in desc_text: continue
                    video_url = f"https://www.douyin.com/video/{item['id']}"
                    if _is_processed(video_url):
                        skipped += 1
                        continue
                    new_tasks.append({"url": video_url, "title": desc_text[:40]})
            else:
                if keyword_filter: self.safe_log("⚠️ 原始链接缺少文本元数据，无法执行精准关键词命中，默认进行无差别链接导入")
                for video_url in links:
                    if _is_processed(video_url):
                        skipped += 1
                        continue
                    new_tasks.append({"url": video_url, "title": ""})
            if skipped > 0:
                self.safe_log(f"⏭️ 已跳过 {skipped} 个已处理链接")
            return new_tasks
        except Exception as e:
            self._write_error_log("主页收集链接异常")
            self.safe_log(f"❌ 收集失败: {e}")
            return None
        finally:
            playlist_mod.log = original_playlist_log

    def _collect_links_only(self, url, keyword_filter):
        """收集链接并追加到 playlist_links.json，同时显示在任务面板（不下载）"""
        new_tasks = self._collect_links_internal(url, keyword_filter)
        if new_tasks is None: self.collecting = False; return
        if not new_tasks:
            self.safe_log("🏁 精准筛选后没有新链接，无需更新列表")
            self.collecting = False; return

        # 更新任务面板（同步添加，确保显示后再继续）
        task_list = [(t["url"], t["title"]) for t in new_tasks]
        self._add_tasks_to_panel_sync(task_list)

        # 追加到文件
        links_file = os.path.join(BASE_DIR, "playlist_links.json")
        existing = []
        if os.path.exists(links_file):
            try:
                with self.file_lock:
                    with open(links_file, encoding="utf-8") as f: existing = json.load(f)
            except: pass
        existing_urls = {item.get("url") if isinstance(item, dict) else item for item in existing}
        added = 0
        for task in new_tasks:
            if task["url"] not in existing_urls:
                existing.append(task)
                existing_urls.add(task["url"])
                added += 1
        with self.file_lock:
            with open(links_file, "w", encoding="utf-8") as f:
                json.dump(existing, f, ensure_ascii=False, indent=2)
        self.safe_result(f"✅ 新增 {added} 个链接，已加入任务面板，列表总计 {len(existing)} 个待处理任务")
        self.root.after(500, self.refresh_stats)
        self.collecting = False

    def _collect_and_download(self, url, keyword_filter, workers):
        """收集链接后直接下载，不保存文件"""
        new_tasks = self._collect_links_internal(url, keyword_filter)
        if new_tasks is None:
            self.collecting = False; return
        if not new_tasks:
            self.safe_log("🏁 精准筛选后，没有发现匹配对应关键词的视频。任务结束。")
            self.collecting = False; return

        # 同步添加到面板
        task_list = [(t["url"], t["title"]) for t in new_tasks]
        self._add_tasks_to_panel_sync(task_list)

        tasks = [(task["url"], task["title"]) for task in new_tasks]
        self.safe_log(f"📥 收集到 {len(tasks)} 个视频，开始下载（线程数: {workers}）...")
        self._execute_download(tasks, workers)
        self.collecting = False

    # ===================== 动态监控下载 =====================
    def process_pending_list(self):
        if self.downloading:
            # 停止下载
            self.safe_log("🛑 正在停止动态下载...")
            self.stop_download_event.set()
            self.downloading = False
            self.pending_btn.config(text="📥 处理待处理列表")
            return

        # 启动动态下载
        links_file = os.path.join(BASE_DIR, "playlist_links.json")
        if not os.path.exists(links_file) or os.path.getsize(links_file) == 0:
            self.safe_result("📭 列表为空，请先爬取主页获取链接")
            return

        workers = simpledialog.askinteger("线程设置", "请输入并行下载线程数(1~5)：",
                                         initialvalue=2, minvalue=1, maxvalue=5)
        if not workers: workers = 2
        self.safe_log(f"📥 启动动态监控下载（线程数: {workers}），可同时爬取新链接")
        self.downloading = True
        self.stop_download_event.clear()
        self.download_thread = threading.Thread(target=self._dynamic_download_worker, args=(workers,), daemon=True)
        self.download_thread.start()
        self.pending_btn.config(text="🛑 停止处理")

    def _dynamic_download_worker(self, max_workers):
        """持续监控 playlist_links.json，自动下载新链接"""
        processed_urls = set()  # 避免重复提交
        idle_count = 0
        max_idle = 6  # 连续6次无新任务则自动停止 (约30秒)

        try:
            while not self.stop_download_event.is_set():
                links_file = os.path.join(BASE_DIR, "playlist_links.json")
                if not os.path.exists(links_file):
                    time.sleep(5)
                    idle_count += 1
                    if idle_count >= max_idle:
                        self.safe_log("🛑 列表已处理完毕，自动停止监控")
                        break
                    continue

                try:
                    with self.file_lock:
                        with open(links_file, encoding="utf-8") as f:
                            data = json.load(f)
                except:
                    time.sleep(5)
                    continue

                # 提取未处理且未提交的链接
                new_tasks = []
                for item in data:
                    if isinstance(item, dict):
                        url = item.get("url", "")
                        title = item.get("title", "")
                    else:
                        url = str(item)
                        title = ""
                    if url and url not in processed_urls and not _is_processed(url):
                        new_tasks.append((url, title))
                        processed_urls.add(url)

                if new_tasks:
                    idle_count = 0
                    self.safe_log(f"📋 发现 {len(new_tasks)} 个新任务，加入下载队列")
                    # 同步添加到面板，确保下载前任务已显示
                    self._add_tasks_to_panel_sync(new_tasks)
                    # 开始下载这批任务
                    self._execute_download(new_tasks, max_workers)
                else:
                    idle_count += 1
                    if idle_count >= max_idle:
                        self.safe_log("🛑 较长时间无新链接，自动停止监控")
                        break

                # 等待一段时间再检查
                self.stop_download_event.wait(5)

        except Exception as e:
            self._write_error_log("动态下载异常")
            self.safe_log(f"❌ 动态下载错误: {e}")
        finally:
            self.downloading = False
            self.root.after(0, lambda: self.pending_btn.config(text="📥 处理待处理列表"))
            self.safe_log("🏁 动态下载线程已退出")
            self.root.after(500, self.refresh_stats)

    def _execute_download(self, tasks, max_workers):
        """执行一批下载任务，并输出批量进度。下载成功后自动从文件中移除对应链接"""
        import knowledge_base.collectors.video as video_mod
        original_video_log = video_mod.log if hasattr(video_mod, 'log') else print
        def filtered_video_log(msg):
            if not any(skip in msg for skip in ["🎯 处理:", "已滚动", "📡 API", "🏁 所有视频"]):
                self.safe_log(f"[视频下载] {msg}")
        video_mod.log = filtered_video_log
        try:
            def process(task_item):
                video_url, formatted_name = task_item
                if _is_processed(video_url):
                    self.safe_update_task(video_url, "跳过")
                    self._remove_from_file(video_url)  # 确保陈旧条目也被清理
                    return
                self.safe_update_task(video_url, "下载中")
                from playwright.sync_api import sync_playwright
                try:
                    with sync_playwright() as p:
                        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
                        run_download(browser, video_url, title_hint=formatted_name)
                        browser.close()
                    self.safe_update_task(video_url, "完成")
                    # 下载成功后立即从文件中移除该链接
                    self._remove_from_file(video_url)
                except Exception as e:
                    self._write_error_log(f"下载失败: {video_url[:60]}")
                    self.safe_update_task(video_url, f"失败: {e}")

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [executor.submit(process, (url, f"{datetime.now().strftime('%Y-%m-%d')}-{title[:25]}" if title else ""))
                           for url, title in tasks]
                total = len(futures)
                completed = 0
                for future in as_completed(futures):
                    completed += 1
                    self.safe_log(f"📦 批量下载进度: {completed}/{total}")
                    future.result()  # 触发异常
        except Exception as e:
            self._write_error_log("批量下载异常")
            self.safe_log(f"❌ 下载失败: {e}")
        finally:
            video_mod.log = original_video_log

    # ========== 抖音关键词匹配采集 ==========
    def douyin_keyword_task(self):
        self.insert_separator("抖音关键词匹配采集")
        keyword = simpledialog.askstring("抖音匹配任务", "请输入要在抖音搜索框检索的【匹配关键词】:")
        if not keyword: return
        keyword = keyword.strip()
        max_videos = simpledialog.askinteger("采集体量", "请输入预计要搜刮分析的视频数量限制:", initialvalue=5, minvalue=1, maxvalue=50)
        if not max_videos: max_videos = 5
        self.safe_log(f"🎵 启动抖音匹配检索流，寻找关于 [{keyword}] 的最新视频并生成笔记（限制：{max_videos}个）...")
        threading.Thread(target=self._process_douyin_keyword, args=(keyword, max_videos), daemon=True).start()

    def _process_douyin_keyword(self, keyword, max_videos):
        try:
            from playwright.sync_api import sync_playwright
            import urllib.parse
            user_data_dir = os.path.join(BASE_DIR, "browser_user_data")
            if not os.path.exists(user_data_dir): os.makedirs(user_data_dir)
            self.safe_log("🌐 正在启动强力解析引擎...")
            with sync_playwright() as p:
                context = p.chromium.launch_persistent_context(user_data_dir=user_data_dir, headless=False,
                                                               args=["--no-sandbox", "--disable-blink-features=AutomationControlled"])
                page = context.pages[0] if context.pages else context.new_page()
                page.set_viewport_size({"width":1366, "height":768})
                encoded_keyword = urllib.parse.quote(keyword)
                search_url = f"https://www.douyin.com/search/{encoded_keyword}?type=video"
                page.goto(search_url, wait_until="commit", timeout=20000)
                for _ in range(10): page.wait_for_timeout(1000)
                for _ in range(5): page.evaluate("window.scrollBy(0, 700);"); page.wait_for_timeout(2500)
                raw_data = page.evaluate("""() => {
                    const cards = document.querySelectorAll('[data-e2e="search-card"]');
                    const results = [];
                    cards.forEach(card => {
                        const a = card.querySelector('a[href*="/video/"]');
                        const desc = card.innerText || "";
                        if (a && a.href) results.push({ href: a.href, desc: desc.replace(/\\n/g, ' ') });
                    });
                    return results;
                }""")
                self.safe_log(f"📊 捕获到 {len(raw_data)} 个候选视频")
                candidates = []
                for item in raw_data:
                    match = re.search(r'video/(\d+)', str(item['href']))
                    if match:
                        v_url = f"https://www.douyin.com/video/{match.group(1)}"
                        if not _is_processed(v_url): candidates.append({"url": v_url, "title": item['desc']})
                final_tasks = candidates[:max_videos]
                if not final_tasks: self.safe_log("❌ 未找到可用的视频。"); context.close(); return
                self.safe_log(f"🎯 最终选择 {len(final_tasks)} 个视频进行处理...")
                self.task_panel.reset_counts()
                current_date = datetime.now().strftime("%Y-%m-%d")
                # 同步添加任务到面板
                task_list = [(t['url'], t['title']) for t in final_tasks]
                self._add_tasks_to_panel_sync(task_list)
                browser = context.browser
                for idx, task in enumerate(final_tasks):
                    v_url = task['url']
                    clean_title = re.sub(r'[\/:*?"<>|#\s,，.。!！\-_\+]', '', task['title'])[:25] or "未命名视频"
                    custom_name = f"{current_date}-{clean_title}"
                    self.safe_update_task(v_url, "下载中")
                    self.safe_log(f"📝 处理视频 ({idx+1}/{len(final_tasks)}): {custom_name}")
                    try:
                        run_download(browser, v_url, title_hint=custom_name)
                        self.safe_update_task(v_url, "完成")
                        self._remove_from_file(v_url)  # 清理对应的任务文件条目
                    except Exception as e:
                        self._write_error_log(f"关键词任务失败: {v_url}")
                        self.safe_update_task(v_url, f"失败: {e}")
                context.close()
            self.safe_result("✅ 抖音关键词匹配采集任务结束")
            self.root.after(500, self.refresh_stats)
        except Exception as e:
            self._write_error_log("抖音关键词调度异常")
            self.safe_log(f"❌ 运行故障: {e}")

if __name__ == "__main__":
    root = tk.Tk()
    app = App(root)
    root.mainloop()