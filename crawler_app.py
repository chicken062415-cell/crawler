import os
import re
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse
import requests
from requests.adapters import HTTPAdapter
from bs4 import BeautifulSoup
import customtkinter as ctk
from tkinter import messagebox
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")

CONTENT_TYPE_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


class ImageCrawlerApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("이미지 자동 수집기 v5.1 (동적 JS/병렬 최적화)")
        self.geometry("520x400")
        self.is_running = False

        self.url_label = ctk.CTkLabel(self, text="2페이지 주소를 그대로 복사해서 붙여넣으세요:")
        self.url_label.pack(pady=(25, 5))
        self.url_entry = ctk.CTkEntry(self, width=440, placeholder_text="예: https://example.com?page=2")
        self.url_entry.pack(pady=5)

        self.js_mode_var = ctk.BooleanVar(value=True)
        self.js_checkbox = ctk.CTkCheckBox(
            self,
            text="동적 JavaScript 렌더링 모드 (Playwright + 자동 스크롤)",
            variable=self.js_mode_var,
        )
        self.js_checkbox.pack(pady=(12, 5))

        self.btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.btn_frame.pack(pady=15)

        self.start_btn = ctk.CTkButton(self.btn_frame, text="1페이지부터 끝까지 자동 수집", command=self.start_thread)
        self.start_btn.pack(side="left", padx=5)

        self.stop_btn = ctk.CTkButton(
            self.btn_frame, text="중지", fg_color="red", hover_color="darkred", state="disabled", command=self.stop_crawling
        )
        self.stop_btn.pack(side="left", padx=5)

        self.status_label = ctk.CTkLabel(self, text="대기 중...", text_color="gray", wraplength=460)
        self.status_label.pack(pady=10)

    def update_status(self, text, color="black"):
        self.after(0, lambda: self.status_label.configure(text=text, text_color=color))

    def set_controls_state(self, running: bool):
        def _update():
            self.start_btn.configure(state="disabled" if running else "normal")
            self.js_checkbox.configure(state="disabled" if running else "normal")
            self.stop_btn.configure(state="normal" if running else "disabled")

        self.after(0, _update)

    def stop_crawling(self):
        self.is_running = False
        self.update_status("중지 요청됨... 현재 진행 중인 작업을 마무리합니다.", "orange")

    def start_thread(self):
        # 메인 스레드에서 UI 값 읽기 및 사전 검증
        sample_url = self.url_entry.get().strip()
        use_js = self.js_mode_var.get()

        if not sample_url:
            self.update_status("오류: 주소를 입력해주세요.", "red")
            return

        if not re.search(r'[?&]page=\d+', sample_url):
            self.update_status("오류: 주소에 'page=숫자' 형식이 없습니다. 2페이지 주소를 복사해주세요.", "red")
            return

        self.is_running = True
        self.set_controls_state(running=True)
        self.update_status("작업 준비 중...", "blue")
        threading.Thread(target=self.crawl_images, args=(sample_url, use_js), daemon=True).start()

    def save_debug_report(self, target_url, use_js, status_code, html_text, soup, images):
        report_path = os.path.join(os.getcwd(), "debug_report.txt")
        with open(report_path, "w", encoding="utf-8") as f:
            f.write("=== 접속 진단 리포트 ===\n")
            f.write(f"접속 시도 URL: {target_url}\n")
            f.write(f"동적 JS 모드: {use_js}\n")
            f.write(f"서버 응답 코드: {status_code}\n")
            f.write(f"페이지 제목(Title): {soup.title.string.strip() if soup.title and soup.title.string else '없음'}\n")
            f.write(f"발견된 <img> 태그 총 개수: {len(images)}개\n\n")

            f.write("=== 발견된 <img> 태그 샘플 (최대 10개) ===\n")
            for idx, img in enumerate(images[:10], 1):
                f.write(f"[{idx}] {str(img)}\n")

            f.write("\n=== 페이지 본문 HTML 일부 (상단 1500자) ===\n")
            f.write(html_text[:1500])

    def scroll_page(self, pw_page, max_scrolls=15):
        """Lazy Loading 이미지를 불러오기 위해 페이지 하단까지 단계적으로 스크롤"""
        get_height_js = "document.documentElement.scrollHeight || (document.body ? document.body.scrollHeight : 0)"
        last_height = pw_page.evaluate(get_height_js)

        for _ in range(max_scrolls):
            if not self.is_running:
                break
            pw_page.evaluate("window.scrollBy(0, window.innerHeight * 0.85)")
            time.sleep(0.4)
            new_height = pw_page.evaluate(get_height_js)
            current_pos = pw_page.evaluate("window.scrollY + window.innerHeight")
            if current_pos >= new_height and new_height == last_height:
                break
            last_height = new_height

        # 스크롤 직후 지연 로딩된 이미지 요청이 완료될 시간 확보
        try:
            pw_page.wait_for_load_state("networkidle", timeout=2000)
        except PlaywrightTimeoutError:
            pass

    def extract_image_url(self, img):
        """다양한 지연 로딩 속성 및 srcset에서 유효한 이미지 URL 추출"""
        candidates = [
            img.get("data-src"),
            img.get("data-original"),
            img.get("data-lazy"),
            img.get("data-lazy-src"),
            img.get("src"),
        ]
        for url in candidates:
            if url and not url.strip().startswith("data:image"):
                return url.strip()

        srcset = img.get("srcset") or img.get("data-srcset")
        if srcset:
            parts = [item.strip().split(" ")[0] for item in srcset.split(",") if item.strip()]
            for url in reversed(parts):
                if not url.startswith("data:image"):
                    return url
        return None

    def download_single_image(self, session, url):
        """개별 이미지 다운로드 (병렬 워커용)"""
        if not self.is_running:
            return None
        try:
            res = session.get(url, timeout=10)
            if res.status_code != 200 or len(res.content) < 10240:
                return None

            ext = os.path.splitext(urlparse(url).path)[1].lower()
            if ext not in [".jpg", ".jpeg", ".png", ".webp", ".gif"]:
                content_type = res.headers.get("Content-Type", "").split(";")[0].strip().lower()
                ext = CONTENT_TYPE_EXT.get(content_type, ".jpg")

            return res.content, ext
        except Exception:
            return None

    def crawl_images(self, sample_url: str, use_js: bool):
        browser = None
        pw_manager = None
        try:
            save_dir = os.path.join(os.getcwd(), "downloaded_images")
            os.makedirs(save_dir, exist_ok=True)

            user_agent = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            )
            session = requests.Session()
            adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10)
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            session.headers.update({"User-Agent": user_agent})

            pw_page = None
            context = None

            if use_js:
                self.update_status("브라우저 엔진 시작 중...", "blue")
                pw_manager = sync_playwright().start()
                browser = pw_manager.chromium.launch(headless=True)
                context = browser.new_context(
                    user_agent=user_agent,
                    viewport={"width": 1280, "height": 900},
                )
                pw_page = context.new_page()

                # 폰트/미디어 차단으로 렌더링 속도 향상
                pw_page.route(
                    "**/*",
                    lambda route: route.abort()
                    if route.request.resource_type in ("font", "media")
                    else route.continue_(),
                )

            total_count = 0
            last_saved_page = 0
            page = 1
            prev_page_urls = []

            while self.is_running:
                self.update_status(f"{page} 페이지 탐색 중... (현재까지 {total_count}장 저장)", "blue")
                target_url = re.sub(r'([?&]page=)\d+', rf'\g<1>{page}', sample_url)
                session.headers.update({"Referer": target_url})

                if use_js:
                    response = pw_page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
                    status_code = response.status if response else 0
                    try:
                        pw_page.wait_for_load_state("networkidle", timeout=6000)
                    except PlaywrightTimeoutError:
                        pass

                    self.scroll_page(pw_page)
                    html_text = pw_page.content()

                    for cookie in context.cookies():
                        session.cookies.set(
                            cookie["name"],
                            cookie["value"],
                            domain=cookie.get("domain", ""),
                            path=cookie.get("path", "/"),
                        )
                else:
                    res = session.get(target_url, timeout=15)
                    status_code = res.status_code
                    html_text = res.text

                if not self.is_running:
                    break

                soup = BeautifulSoup(html_text, "html.parser")
                images = soup.select("img")

                if page == 1:
                    self.save_debug_report(target_url, use_js, status_code, html_text, soup, images)

                if status_code != 200:
                    self.update_status(f"접속 차단 또는 오류 (코드 {status_code}). debug_report.txt를 확인하세요.", "red")
                    break

                current_page_urls = []
                for img in images:
                    img_url = self.extract_image_url(img)
                    if not img_url:
                        continue

                    full_img_url = urljoin(target_url, img_url)
                    url_path = urlparse(full_img_url).path.lower()
                    if any(kw in url_path for kw in [".svg", "logo", "icon", "banner"]):
                        continue

                    if full_img_url not in current_page_urls:
                        current_page_urls.append(full_img_url)

                if not current_page_urls:
                    if page == 1:
                        self.update_status("1페이지에서 이미지를 찾지 못했습니다. debug_report.txt를 확인해주세요!", "red")
                    else:
                        self.update_status(f"마지막 페이지({page - 1}p)까지 완료! 총 {total_count}장 저장됨", "green")
                    break

                if current_page_urls == prev_page_urls:
                    self.update_status(f"마지막 페이지({page - 1}p) 도달 완료! 총 {total_count}장 저장됨", "green")
                    break

                prev_page_urls = current_page_urls

                # 병렬 다운로드 후 원래 인덱스 순서를 유지하며 파일 저장
                results = {}
                with ThreadPoolExecutor(max_workers=5) as executor:
                    future_to_idx = {
                        executor.submit(self.download_single_image, session, url): idx
                        for idx, url in enumerate(current_page_urls)
                    }
                    for future in as_completed(future_to_idx):
                        idx = future_to_idx[future]
                        data = future.result()
                        if data is not None:
                            results[idx] = data

                page_saved = 0
                for idx in sorted(results.keys()):
                    img_data, ext = results[idx]
                    total_count += 1
                    page_saved += 1
                    filename = f"p{page:03d}_{page_saved:03d}{ext}"
                    with open(os.path.join(save_dir, filename), "wb") as f:
                        f.write(img_data)

                if page_saved > 0:
                    last_saved_page = page

                if not self.is_running:
                    self.update_status(f"사용자 요청으로 중지됨. 총 {total_count}장 저장됨", "orange")
                    break

                if page_saved == 0 and page == 1:
                    self.update_status("이미지 태그는 찾았으나 실제 다운로드가 차단되었습니다. debug_report.txt를 확인하세요.", "red")
                    break
                elif page_saved == 0 and page > 1:
                    self.update_status(f"더 이상 저장할 이미지가 없어 종료합니다. 총 {total_count}장", "green")
                    break

                page += 1
                time.sleep(1)

            if total_count > 0:
                self.after(
                    0,
                    lambda: messagebox.showinfo(
                        "수집 완료", f"총 {last_saved_page}페이지에서 {total_count}장의 이미지를 저장했습니다."
                    ),
                )

        except Exception as e:
            self.update_status(f"실행 중 오류 발생:\n{str(e)}", "red")
        finally:
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass
            if pw_manager:
                try:
                    pw_manager.stop()
                except Exception:
                    pass
            self.is_running = False
            self.set_controls_state(running=False)


if __name__ == "__main__":
    app = ImageCrawlerApp()
    app.mainloop()
