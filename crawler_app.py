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

# PyInstaller(.exe) 실행 시 로컬에 설치된 Playwright 브라우저 폴더를 정확히 찾도록 설정
if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~\\AppData\\Local")),
        "ms-playwright",
    )

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")

MIN_IMAGES_NON_LAST_PAGE = 20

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
        self.title("이미지 자동 수집기 v5.4 (동적 JS/전체·마지막페이지 재검증)")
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
            self.btn_frame,
            text="중지",
            fg_color="red",
            hover_color="darkred",
            state="disabled",
            command=self.stop_crawling,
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

    def sleep_interruptible(self, seconds: float):
        """중지 버튼에 빠르게 반응할 수 있는 분할 대기"""
        end_time = time.time() + seconds
        while time.time() < end_time and self.is_running:
            time.sleep(min(0.5, max(0.0, end_time - time.time())))

    def start_thread(self):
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

    def pick_valid_url(self, candidates, srcset=""):
        for url in candidates:
            if url and not url.strip().startswith("data:image"):
                return url.strip()

        if srcset:
            parts = [item.strip().split(" ")[0] for item in srcset.split(",") if item.strip()]
            for url in reversed(parts):
                if not url.startswith("data:image"):
                    return url
        return None

    def extract_image_url(self, img):
        candidates = [
            img.get("data-src"),
            img.get("data-original"),
            img.get("data-lazy"),
            img.get("data-lazy-src"),
            img.get("src"),
        ]
        srcset = img.get("srcset") or img.get("data-srcset") or ""
        return self.pick_valid_url(candidates, srcset)

    def collect_dom_images(self, pw_page, target_url, collected_urls):
        img_items = pw_page.evaluate(
            """() => {
                return Array.from(document.querySelectorAll('img')).map(img => ({
                    currentSrc: img.currentSrc || '',
                    dataSrc: img.getAttribute('data-src') || '',
                    dataOriginal: img.getAttribute('data-original') || '',
                    dataLazy: img.getAttribute('data-lazy') || '',
                    dataLazySrc: img.getAttribute('data-lazy-src') || '',
                    src: img.getAttribute('src') || '',
                    srcset: img.getAttribute('srcset') || img.getAttribute('data-srcset') || ''
                }));
            }"""
        )

        for item in img_items:
            raw_url = self.pick_valid_url(
                [
                    item["dataSrc"],
                    item["dataOriginal"],
                    item["dataLazy"],
                    item["dataLazySrc"],
                    item["currentSrc"],
                    item["src"],
                ],
                item["srcset"],
            )
            if not raw_url:
                continue

            full_img_url = urljoin(target_url, raw_url)
            url_path = urlparse(full_img_url).path.lower()
            if any(kw in url_path for kw in [".svg", "logo", "icon", "banner"]):
                continue

            if full_img_url not in collected_urls:
                collected_urls.append(full_img_url)

    def wait_for_images_complete(self, pw_page, timeout_sec=8.0):
        deadline = time.time() + timeout_sec
        while time.time() < deadline and self.is_running:
            all_done = pw_page.evaluate(
                """() => {
                    const imgs = Array.from(document.images);
                    if (imgs.length === 0) return true;
                    return imgs.every(img => img.complete || !img.getAttribute('src'));
                }"""
            )
            if all_done:
                break
            time.sleep(0.5)

    def scroll_and_collect(self, pw_page, target_url, max_scrolls=50, step_sleep=0.7, final_wait=6.0):
        collected_urls = []
        get_height_js = "document.documentElement.scrollHeight || (document.body ? document.body.scrollHeight : 0)"

        self.collect_dom_images(pw_page, target_url, collected_urls)
        last_height = pw_page.evaluate(get_height_js)

        for _ in range(max_scrolls):
            if not self.is_running:
                break

            pw_page.evaluate("window.scrollBy(0, window.innerHeight * 0.75)")
            time.sleep(step_sleep)

            self.wait_for_images_complete(pw_page, timeout_sec=2.0)
            self.collect_dom_images(pw_page, target_url, collected_urls)

            new_height = pw_page.evaluate(get_height_js)
            current_pos = pw_page.evaluate("window.scrollY + window.innerHeight")
            if current_pos >= new_height and new_height == last_height:
                break
            last_height = new_height

        try:
            pw_page.wait_for_load_state("networkidle", timeout=4000)
        except PlaywrightTimeoutError:
            pass

        self.wait_for_images_complete(pw_page, timeout_sec=final_wait)
        self.collect_dom_images(pw_page, target_url, collected_urls)
        return collected_urls

    def fetch_page_urls(self, session, pw_page, context, target_url, use_js, step_sleep=0.7, final_wait=6.0):
        session.headers.update({"Referer": target_url})
        if use_js:
            response = pw_page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
            status_code = response.status if response else 0
            try:
                pw_page.wait_for_load_state("networkidle", timeout=8000)
            except PlaywrightTimeoutError:
                pass

            urls = self.scroll_and_collect(pw_page, target_url, step_sleep=step_sleep, final_wait=final_wait)
            html_text = pw_page.content()

            for cookie in context.cookies():
                session.cookies.set(
                    cookie["name"],
                    cookie["value"],
                    domain=cookie.get("domain", ""),
                    path=cookie.get("path", "/"),
                )
            return status_code, html_text, urls
        else:
            res = session.get(target_url, timeout=15)
            soup_static = BeautifulSoup(res.text, "html.parser")
            urls = []
            for img in soup_static.select("img"):
                img_url = self.extract_image_url(img)
                if not img_url:
                    continue
                full_img_url = urljoin(target_url, img_url)
                url_path = urlparse(full_img_url).path.lower()
                if any(kw in url_path for kw in [".svg", "logo", "icon", "banner"]):
                    continue
                if full_img_url not in urls:
                    urls.append(full_img_url)
            return res.status_code, res.text, urls

    def download_single_image(self, session, url):
        """('ok', data, ext) / ('skip', None, None) / ('retry', None, None) 반환"""
        if not self.is_running:
            return "retry", None, None
        try:
            res = session.get(url, timeout=12)
            if res.status_code in (404, 410):
                return "skip", None, None
            if res.status_code != 200:
                return "retry", None, None
            if len(res.content) < 10240:
                return "skip", None, None

            ext = os.path.splitext(urlparse(url).path)[1].lower()
            if ext not in [".jpg", ".jpeg", ".png", ".webp", ".gif"]:
                content_type = res.headers.get("Content-Type", "").split(";")[0].strip().lower()
                ext = CONTENT_TYPE_EXT.get(content_type, ".jpg")

            return "ok", res.content, ext
        except Exception:
            return "retry", None, None

    def download_urls_batch(self, session, urls, save_dir, page_num, start_index, downloaded_set, skipped_set):
        """주어진 URL 목록을 병렬 다운로드하고, 일시적 실패 항목은 1회 자동 재시도"""
        if not urls:
            return 0

        def _run_pool(target_urls):
            results = {}
            with ThreadPoolExecutor(max_workers=5) as executor:
                future_to_idx = {
                    executor.submit(self.download_single_image, session, url): idx
                    for idx, url in enumerate(target_urls)
                }
                for future in as_completed(future_to_idx):
                    idx = future_to_idx[future]
                    results[idx] = future.result()
            return results

        results = _run_pool(urls)
        retry_indices = [idx for idx, (status, _, _) in results.items() if status == "retry"]

        if retry_indices and self.is_running:
            time.sleep(1.5)
            retry_urls = [urls[i] for i in retry_indices]
            retry_results = _run_pool(retry_urls)
            for pos, orig_idx in enumerate(retry_indices):
                results[orig_idx] = retry_results[pos]

        saved_now = 0
        for idx in sorted(results.keys()):
            status, img_data, ext = results[idx]
            url = urls[idx]
            if status == "skip":
                skipped_set.add(url)
                continue
            if status != "ok" or img_data is None:
                continue

            saved_now += 1
            file_idx = start_index + saved_now
            filename = f"p{page_num:03d}_{file_idx:03d}{ext}"
            with open(os.path.join(save_dir, filename), "wb") as f:
                f.write(img_data)
            downloaded_set.add(url)

        return saved_now

    def verify_and_recover_page(self, prev_page, record, session, pw_page, context, save_dir, use_js):
        """마지막 페이지가 아닌 페이지가 20장 미만일 때 정밀 재검증 및 누락분 다운로드"""
        recovered_total = 0
        for attempt in range(1, 3):
            if not self.is_running or record["saved_count"] >= MIN_IMAGES_NON_LAST_PAGE:
                break

            self.update_status(
                f"{prev_page}p 누락 감지 ({record['saved_count']}장 < {MIN_IMAGES_NON_LAST_PAGE}장) "
                f"— 재검증 중 ({attempt}/2)...",
                "orange",
            )
            status_code, _, refreshed_urls = self.fetch_page_urls(
                session,
                pw_page,
                context,
                record["url"],
                use_js,
                step_sleep=1.2,
                final_wait=10.0,
            )
            if status_code != 200 or not self.is_running:
                break

            missing_urls = [
                u
                for u in refreshed_urls
                if u not in record["downloaded_urls"] and u not in record["skipped_urls"]
            ]
            if not missing_urls:
                self.sleep_interruptible(1.5)
                continue

            added = self.download_urls_batch(
                session,
                missing_urls,
                save_dir,
                prev_page,
                record["saved_count"],
                record["downloaded_urls"],
                record["skipped_urls"],
            )
            record["saved_count"] += added
            recovered_total += added

        return recovered_total

    def verify_and_recover_last_page(self, last_page, record, session, pw_page, context, save_dir, use_js):
        """마지막 페이지 다운로드 후 3초 대기 -> 전체 그림 수와 비교 -> 누락 시 재다운로드 반복"""
        recovered_total = 0
        max_rounds = 8

        for round_idx in range(1, max_rounds + 1):
            if not self.is_running:
                break

            self.update_status(
                f"마지막 페이지({last_page}p) 누락 확인 대기 중... (3초 후 검증 {round_idx}회차)",
                "blue",
            )
            self.sleep_interruptible(3.0)
            if not self.is_running:
                break

            status_code, _, refreshed_urls = self.fetch_page_urls(
                session,
                pw_page,
                context,
                record["url"],
                use_js,
                step_sleep=1.0,
                final_wait=8.0,
            )
            if status_code != 200 or not self.is_running:
                break

            missing_urls = [
                u
                for u in refreshed_urls
                if u not in record["downloaded_urls"] and u not in record["skipped_urls"]
            ]

            if not missing_urls:
                break

            self.update_status(
                f"마지막 페이지({last_page}p) 누락 {len(missing_urls)}장 발견 — 추가 다운로드 중...",
                "orange",
            )
            added = self.download_urls_batch(
                session,
                missing_urls,
                save_dir,
                last_page,
                record["saved_count"],
                record["downloaded_urls"],
                record["skipped_urls"],
            )
            record["saved_count"] += added
            recovered_total += added

            if added == 0:
                break

        return recovered_total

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
            page_records = {}
            incomplete_pages = []
            reached_end_naturally = False

            while self.is_running:
                self.update_status(f"{page} 페이지 탐색 및 이미지 로딩 대기 중... (현재까지 {total_count}장 저장)", "blue")
                target_url = re.sub(r'([?&]page=)\d+', rf'\g<1>{page}', sample_url)

                status_code, html_text, current_page_urls = self.fetch_page_urls(
                    session, pw_page, context, target_url, use_js
                )

                if not self.is_running:
                    break

                if page == 1:
                    soup = BeautifulSoup(html_text, "html.parser")
                    self.save_debug_report(target_url, use_js, status_code, html_text, soup, soup.select("img"))

                if status_code != 200:
                    self.update_status(f"접속 차단 또는 오류 (코드 {status_code}). debug_report.txt를 확인하세요.", "red")
                    break

                if not current_page_urls:
                    if page == 1:
                        self.update_status("1페이지에서 이미지를 찾지 못했습니다. debug_report.txt를 확인해주세요!", "red")
                    else:
                        reached_end_naturally = True
                    break

                if current_page_urls == prev_page_urls:
                    reached_end_naturally = True
                    break

                # 직전 페이지(page - 1)가 마지막 페이지가 아님이 확정됨 -> 20장 미만 시 누락 재검증
                if page > 1 and (page - 1) in page_records:
                    prev_rec = page_records[page - 1]
                    if prev_rec["saved_count"] < MIN_IMAGES_NON_LAST_PAGE:
                        recovered = self.verify_and_recover_page(
                            page - 1, prev_rec, session, pw_page, context, save_dir, use_js
                        )
                        total_count += recovered
                        if prev_rec["saved_count"] < MIN_IMAGES_NON_LAST_PAGE:
                            incomplete_pages.append((page - 1, prev_rec["saved_count"]))

                if not self.is_running:
                    break

                prev_page_urls = current_page_urls
                session.headers.update({"Referer": target_url})
                self.update_status(
                    f"{page} 페이지 이미지 {len(current_page_urls)}개 발견, 다운로드 중...", "blue"
                )

                downloaded_set = set()
                skipped_set = set()
                page_saved = self.download_urls_batch(
                    session, current_page_urls, save_dir, page, 0, downloaded_set, skipped_set
                )
                total_count += page_saved
                page_records[page] = {
                    "url": target_url,
                    "downloaded_urls": downloaded_set,
                    "skipped_urls": skipped_set,
                    "saved_count": page_saved,
                }

                if page_saved > 0:
                    last_saved_page = page

                if not self.is_running:
                    self.update_status(f"사용자 요청으로 중지됨. 총 {total_count}장 저장됨", "orange")
                    break

                if page_saved == 0 and page == 1:
                    self.update_status("이미지 태그는 찾았으나 실제 다운로드가 차단되었습니다. debug_report.txt를 확인하세요.", "red")
                    break
                elif page_saved == 0 and page > 1:
                    reached_end_naturally = True
                    break

                page += 1
                time.sleep(1)

            # 마지막 페이지 누락 보완 (3초 대기 후 전체 그림 수 대조 및 반복 재수집)
            if reached_end_naturally and self.is_running and last_saved_page in page_records:
                last_rec = page_records[last_saved_page]
                recovered_last = self.verify_and_recover_last_page(
                    last_saved_page, last_rec, session, pw_page, context, save_dir, use_js
                )
                total_count += recovered_last
                self.update_status(
                    f"마지막 페이지({last_saved_page}p) 검증 완료! 총 {total_count}장 저장됨", "green"
                )

            if total_count > 0:
                msg = f"총 {last_saved_page}페이지에서 {total_count}장의 이미지를 저장했습니다."
                if incomplete_pages:
                    warn_list = ", ".join([f"{p}p({cnt}장)" for p, cnt in incomplete_pages])
                    msg += f"\n\n[주의] 재검증 후에도 20장 미만인 페이지: {warn_list}"
                self.after(0, lambda m=msg: messagebox.showinfo("수집 완료", m))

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
