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
        self.title("이미지 자동 수집기 v2")
        self.geometry("480x380")

        self.url_label = ctk.CTkLabel(self, text="2페이지 주소를 그대로 복사해서 붙여넣으세요:")
        self.url_label.pack(pady=(20, 5))
        self.url_entry = ctk.CTkEntry(self, width=400, placeholder_text="예: https://example.com")
        self.url_entry.pack(pady=5)

        self.page_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.page_frame.pack(pady=15)
        
        self.start_entry = ctk.CTkEntry(self.page_frame, width=80, placeholder_text="시작 (1)")
        self.start_entry.pack(side="left", padx=5)
        ctk.CTkLabel(self.page_frame, text="~").pack(side="left")
        self.end_entry = ctk.CTkEntry(self.page_frame, width=80, placeholder_text="끝 (5)")
        self.end_entry.pack(side="left", padx=5)

        self.start_btn = ctk.CTkButton(self, text="이미지 다운로드 시작", command=self.start_thread)
        self.start_btn.pack(pady=15)

        self.status_label = ctk.CTkLabel(self, text="대기 중...", text_color="gray", wraplength=420)
        self.status_label.pack(pady=10)

    def update_status(self, text, color="black"):
        # 화면 글씨가 즉시 바뀌도록 강제 업데이트
        self.after(0, lambda: self.status_label.configure(text=text, text_color=color))

    def start_thread(self):
        self.update_status("작업 준비 중...", "blue")
        threading.Thread(target=self.crawl_images, daemon=True).start()

    def crawl_images(self):
        try:
            sample_url = self.url_entry.get().strip()
            if not sample_url:
                self.update_status("오류: 주소를 입력해주세요.", "red")
                return

            if "page=" not in sample_url:
                self.update_status(f"오류: 주소에 'page='가 없습니다.\n입력된 주소: {sample_url[:40]}...", "red")
                return

            try:
                start_page = int(self.start_entry.get())
                end_page = int(self.end_entry.get())
            except ValueError:
                self.update_status("오류: 시작/끝 페이지에 숫자만 입력해주세요.", "red")
                return

            self.after(0, lambda: self.start_btn.configure(state="disabled"))
            save_dir = os.path.join(os.getcwd(), "downloaded_images")
            os.makedirs(save_dir, exist_ok=True)
            
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Referer": sample_url
            }

            count = 0
            for page in range(start_page, end_page + 1):
                self.update_status(f"{page} 페이지 접속 및 분석 중...", "blue")
                target_url = re.sub(r'([?&]page=)\d+', rf'\g<1>{page}', sample_url)
                
                res = requests.get(target_url, headers=headers, timeout=15)
                res.raise_for_status()
                soup = BeautifulSoup(res.text, "html.parser")

                images = soup.select("img")
                self.update_status(f"{page} 페이지에서 {len(images)}개 이미지 태그 발견. 다운로드 중...", "blue")

                for img in images:
                    img_url = img.get("data-src") or img.get("src")
                    if not img_url:
                        continue
                    
                    full_img_url = urljoin(target_url, img_url)
                    if any(ext in full_img_url.lower() for ext in ['.svg', 'logo', 'icon', 'banner']):
                        continue

                    img_res = requests.get(full_img_url, headers=headers, timeout=10)
                    img_data = img_res.content
                    
                    if len(img_data) < 10240:
                        continue

                    count += 1
                    file_path = os.path.join(save_dir, f"page{page}_{count}.jpg")
                    with open(file_path, "wb") as f:
                        f.write(img_data)
                
                time.sleep(1)

            self.update_status(f"완료! 총 {count}장 저장됨 (폴더: downloaded_images)", "green")
            self.after(0, lambda: messagebox.showinfo("완료", f"총 {count}장이 저장되었습니다."))

        except Exception as e:
            self.update_status(f"실행 중 오류 발생:\n{str(e)}", "red")
        finally:
            self.after(0, lambda: self.start_btn.configure(state="normal"))

if __name__ == "__main__":
    app = ImageCrawlerApp()
    app.mainloop()
