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
        self.title("이미지 자동 수집기")
        self.geometry("480x360")

        # 1. URL 입력창
        self.url_label = ctk.CTkLabel(self, text="2페이지 주소를 그대로 복사해서 붙여넣으세요:")
        self.url_label.pack(pady=(20, 5))
        self.url_entry = ctk.CTkEntry(self, width=400, placeholder_text="예: https://example.com")
        self.url_entry.pack(pady=5)

        # 2. 페이지 범위 입력창
        self.page_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.page_frame.pack(pady=15)
        
        self.start_entry = ctk.CTkEntry(self.page_frame, width=80, placeholder_text="시작 (1)")
        self.start_entry.pack(side="left", padx=5)
        ctk.CTkLabel(self.page_frame, text="~").pack(side="left")
        self.end_entry = ctk.CTkEntry(self.page_frame, width=80, placeholder_text="끝 (5)")
        self.end_entry.pack(side="left", padx=5)

        # 3. 다운로드 시작 버튼
        self.start_btn = ctk.CTkButton(self, text="이미지 다운로드 시작", command=self.start_thread)
        self.start_btn.pack(pady=15)

        # 4. 진행 상태 표시
        self.status_label = ctk.CTkLabel(self, text="대기 중...", text_color="gray")
        self.status_label.pack(pady=5)

    def start_thread(self):
        threading.Thread(target=self.crawl_images, daemon=True).start()

    def crawl_images(self):
        sample_url = self.url_entry.get().strip()
        if "&page=" not in sample_url and "?page=" not in sample_url:
            messagebox.showerror("주소 오류", "주소에 '&page=숫자' 형태가 포함되어 있어야 합니다.\n2페이지로 이동한 뒤 주소를 복사해 주세요.")
            return

        try:
            start_page = int(self.start_entry.get())
            end_page = int(self.end_entry.get())
        except ValueError:
            messagebox.showerror("입력 오류", "페이지 번호는 숫자로 입력해주세요.")
            return

        self.start_btn.configure(state="disabled")
        os.makedirs("downloaded_images", exist_ok=True)
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Referer": sample_url
        }

        count = 0
        for page in range(start_page, end_page + 1):
            self.status_label.configure(text=f"{page} 페이지 수집 중...")
            
            # 주소 안의 page=숫자 부분을 현재 페이지 번호로 자동 교체
            target_url = re.sub(r'([?&]page=)\d+', rf'\g<1>{page}', sample_url)
            
            try:
                res = requests.get(target_url, headers=headers, timeout=10)
                soup = BeautifulSoup(res.text, "html.parser")

                # [핵심] 현재는 페이지 내 모든 이미지를 가져옵니다. 
                # 아이콘/배너까지 같이 받아진다면 아래 select 부분을 수정해야 합니다.
                images = soup.select("img") 

                for img in images:
                    # 지연 로딩(data-src) 방식과 일반 방식(src) 모두 대응
                    img_url = img.get("data-src") or img.get("src")
                    if not img_url:
                        continue
                    
                    # 상대 경로(/images/1.jpg)를 전체 주소로 변환
                    full_img_url = urljoin(target_url, img_url)

                    # 로고나 작은 아이콘(svg, gif 등) 제외 필터링
                    if any(ext in full_img_url.lower() for ext in ['.svg', 'logo', 'icon', 'banner']):
                        continue

                    img_data = requests.get(full_img_url, headers=headers, timeout=10).content
                    
                    # 용량이 너무 작은 파일(10KB 미만, 아이콘 등)은 저장 건너뛰기
                    if len(img_data) < 10240:
                        continue

                    count += 1
                    with open(f"downloaded_images/page{page}_{count}.jpg", "wb") as f:
                        f.write(img_data)
                
                time.sleep(1) # 서버 차단 방지용 1초 대기

            except Exception as e:
                print(f"{page}페이지 오류: {e}")

        self.status_label.configure(text=f"완료! 총 {count}장 저장됨")
        self.start_btn.configure(state="normal")
        messagebox.showinfo("완료", f"downloaded_images 폴더에 총 {count}장이 저장되었습니다.")

if __name__ == "__main__":
    app = ImageCrawlerApp()
    app.mainloop()
