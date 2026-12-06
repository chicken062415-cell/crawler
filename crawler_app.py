import os
import re
import time
import threading
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup
import customtkinter as ctk
from tkinter import messagebox

ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")

class ImageCrawlerApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("이미지 자동 수집기 v4 (자동 진단 포함)")
        self.geometry("500x360")
        self.is_running = False

        self.url_label = ctk.CTkLabel(self, text="2페이지 주소를 그대로 복사해서 붙여넣으세요:")
        self.url_label.pack(pady=(25, 5))
        self.url_entry = ctk.CTkEntry(self, width=420, placeholder_text="예: https://example.com")
        self.url_entry.pack(pady=5)

        self.btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.btn_frame.pack(pady=20)

        self.start_btn = ctk.CTkButton(self.btn_frame, text="1페이지부터 끝까지 자동 수집", command=self.start_thread)
        self.start_btn.pack(side="left", padx=5)

        self.stop_btn = ctk.CTkButton(self.btn_frame, text="중지", fg_color="red", hover_color="darkred", state="disabled", command=self.stop_crawling)
        self.stop_btn.pack(side="left", padx=5)

        self.status_label = ctk.CTkLabel(self, text="대기 중...", text_color="gray", wraplength=440)
        self.status_label.pack(pady=10)

    def update_status(self, text, color="black"):
        self.after(0, lambda: self.status_label.configure(text=text, text_color=color))

    def stop_crawling(self):
        self.is_running = False
        self.update_status("중지 요청됨... 현재 페이지 마무리 후 종료합니다.", "orange")

    def start_thread(self):
        self.is_running = True
        self.update_status("작업 준비 중...", "blue")
        threading.Thread(target=self.crawl_images, daemon=True).start()

    def save_debug_report(self, target_url, res, soup, images):
        # 1페이지 분석 결과를 debug_report.txt로 저장
        report_path = os.path.join(os.getcwd(), "debug_report.txt")
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(f"=== 접속 진단 리포트 ===\n")
            f.write(f"접속 시도 URL: {target_url}\n")
            f.write(f"서버 응답 코드: {res.status_code}\n")
            f.write(f"페이지 제목(Title): {soup.title.string.strip() if soup.title and soup.title.string else '없음'}\n")
            f.write(f"발견된 <img> 태그 총 개수: {len(images)}개\n\n")
            
            f.write("=== 발견된 <img> 태그 샘플 (최대 10개) ===\n")
            for idx, img in enumerate(images[:10], 1):
                f.write(f"[{idx}] {str(img)}\n")
            
            f.write("\n=== 페이지 본문 HTML 일부 (상단 1500자) ===\n")
            f.write(res.text[:1500])

    def crawl_images(self):
        try:
            sample_url = self.url_entry.get().strip()
            if not sample_url:
                self.update_status("오류: 주소를 입력해주세요.", "red")
                return

            if "page=" not in sample_url:
                self.update_status("오류: 주소에 'page='가 없습니다. 2페이지 주소를 복사해주세요.", "red")
                return

            self.after(0, lambda: self.start_btn.configure(state="disabled"))
            self.after(0, lambda: self.stop_btn.configure(state="normal"))

            save_dir = os.path.join(os.getcwd(), "downloaded_images")
            os.makedirs(save_dir, exist_ok=True)
            
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Referer": sample_url
            }

            total_count = 0
            page = 1
            prev_page_urls = set()

            while self.is_running:
                self.update_status(f"{page} 페이지 탐색 중... (현재까지 {total_count}장 저장)", "blue")
                target_url = re.sub(r'([?&]page=)\d+', rf'\g<1>{page}', sample_url)
                
                res = requests.get(target_url, headers=headers, timeout=15)
                soup = BeautifulSoup(res.text, "html.parser")
                images = soup.select("img")

                # 1페이지 접속 시 무조건 진단 리포트 저장
                if page == 1:
                    self.save_debug_report(target_url, res, soup, images)

                if res.status_code != 200:
                    self.update_status(f"접속 차단 또는 오류 (코드 {res.status_code}). debug_report.txt를 확인하세요.", "red")
                    break

                current_page_urls = set()
                for img in images:
                    img_url = (img.get("data-src") or img.get("data-original") or 
                               img.get("data-lazy") or img.get("src"))
                    if not img_url:
                        continue
                    
                    full_img_url = urljoin(target_url, img_url)
                    if any(ext in full_img_url.lower() for ext in ['.svg', 'logo', 'icon', 'banner']):
                        continue
                    
                    current_page_urls.add(full_img_url)

                if not current_page_urls:
                    if page == 1:
                        self.update_status("1페이지에서 이미지를 찾지 못했습니다. 폴더 내 debug_report.txt를 확인해주세요!", "red")
                    else:
                        self.update_status(f"마지막 페이지({page-1}p)까지 완료! 총 {total_count}장 저장됨", "green")
                    break

                if current_page_urls == prev_page_urls:
                    self.update_status(f"마지막 페이지({page-1}p) 도달 완료! 총 {total_count}장 저장됨", "green")
                    break

                prev_page_urls = current_page_urls

                page_saved = 0
                for full_img_url in current_page_urls:
                    if not self.is_running:
                        break
                    try:
                        img_res = requests.get(full_img_url, headers=headers, timeout=10)
                        img_data = img_res.content
                        if len(img_data) < 10240:
                            continue

                        total_count += 1
                        page_saved += 1
                        with open(os.path.join(save_dir, f"p{page}_{page_saved}.jpg"), "wb") as f:
                            f.write(img_data)
                    except Exception:
                        continue

                if page_saved == 0 and page == 1:
                    self.update_status("이미지 태그는 찾았으나 실제 다운로드가 차단되었습니다. debug_report.txt를 확인하세요.", "red")
                    break
                elif page_saved == 0 and page > 1:
                    self.update_status(f"더 이상 저장할 이미지가 없어 종료합니다. 총 {total_count}장", "green")
                    break

                page += 1
                time.sleep(1)

            if total_count > 0:
                self.after(0, lambda: messagebox.showinfo("수집 완료", f"총 {page-1}페이지에서 {total_count}장의 이미지를 저장했습니다."))

        except Exception as e:
            self.update_status(f"실행 중 오류 발생:\n{str(e)}", "red")
        finally:
            self.is_running = False
            self.after(0, lambda: self.start_btn.configure(state="normal"))
            self.after(0, lambda: self.stop_btn.configure(state="disabled"))

if __name__ == "__main__":
    app = ImageCrawlerApp()
    app.mainloop()
