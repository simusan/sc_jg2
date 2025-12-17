import asyncio
import gspread
import pandas as pd
from playwright.async_api import async_playwright, TimeoutError
import sys 
from datetime import datetime, timedelta
import time 
import os 

# 💡 [필수] PyInstaller 환경에서 파일 경로를 정확히 찾기 위한 함수
def resource_path(relative_path):
    try:
        # PyInstaller가 임시 폴더에 추출한 경로 (_MEIPASS)
        base_path = sys._MEIPASS
    except Exception:
        # 일반 Python 환경에서 실행할 때의 현재 경로
        base_path = os.path.abspath(".")

    return os.path.join(base_path, relative_path)
# ----------------------------------------------------------------

# ============== Google Sheet 및 사용자 정보 설정 ==============
# Gspread 인증용 파일 경로 -> 파일 이름만 남깁니다.
CREDENTIALS_FILE_NAME = "my-project-14970-381707-6b14c2f10283.json"

# ============== Google Sheet 및 사용자 정보 설정 ==============
# Gspread 인증용 파일 경로
CREDENTIALS_FILE = r"C:\Users\mangg\OneDrive\바탕 화면\Stack\sc_jg2\my-project-14970-381707-6b14c2f10283.json" 
SPREADSHEET_ID = "1ZIj3eqDeTV1HRwRfEAVNezifUcstvZuPCbPr8-V3V6Y" 
SHEET_NAME = "jg2" 

BASE_RENT_URL = "https://srent.y-sisul.or.kr/page/rent/s06.od.list.asp?sch_sym="
LOGIN_URL = "https://srent.y-sisul.or.kr/page/member/login.asp"

# 💡 이용 동의 및 캡차 선택자
CHECKBOX_SELECTOR_1 = "body > div.fr_body > div.con_bx > div > form > div.bx_confirm_1 > label > input[type=checkbox]"
CHECKBOX_SELECTOR_2 = "body > div.fr_body > div.con_bx > div > form > div.bx_confirm_2 > label > input[type=checkbox]"
CAPTCHA_INPUT_SELECTOR = '//*[@id="txtCaptcha"]' # 캡차 입력 필드

# ======================= 유틸리티 함수 =======================

def format_time_slot(start_hour_str: str) -> str:
    """시작 시간 문자열을 예약 슬롯 형식으로 변환합니다."""
    try:
        start_hour = int(start_hour_str)
        end_hour = start_hour + 2
        return f"{start_hour:02d}:00~{end_hour:02d}:00"
    except ValueError:
        return ""

async def read_sheet_data():
    """Google Sheets에서 ID/PW, YYYY/MM, 예약 우선순위 목록 및 실행 시간을 불러옵니다."""
    try:
        gc = gspread.service_account(filename=CREDENTIALS_FILE)
        sh = gc.open_by_key(SPREADSHEET_ID)
        worksheet = sh.worksheet(SHEET_NAME)
        
        yy = worksheet.acell('B2').value
        mm = worksheet.acell('C2').value
        user_id = worksheet.acell('A7').value
        user_pw = worksheet.acell('B7').value
        
        # 💡 A10, B10, C10 셀에서 실행 시간(시, 분, 초)을 읽어옵니다.
        target_hour = worksheet.acell('A10').value
        target_minute = worksheet.acell('B10').value
        target_second = worksheet.acell('C10').value
        
        # 필수 값 유효성 검사
        if not (yy and mm and user_id and user_pw and target_hour and target_minute and target_second):
            print("❌ 오류: Google Sheets 필수 정보(B2, C2, A7, B7, A10, B10, C10 중) 누락.")
            return '', '', '', [], 0, 0, 0

        # 시간 값 숫자로 변환
        try:
            target_hour = int(target_hour)
            target_minute = int(target_minute)
            target_second = int(target_second)
        except ValueError:
            print("❌ 오류: A10, B10, C10 셀의 실행 시간이 숫자가 아닙니다.")
            return '', '', '', [], 0, 0, 0


        rent_url = f"{BASE_RENT_URL}{yy}-{mm}"
        booking_data = worksheet.get_values('A2:E50')
        target_slots = []
        for row in booking_data:
            if len(row) >= 5 and row[0].strip() and row[3].strip() and row[4].strip(): 
                priority = row[0].strip()
                day = row[3].strip()
                time_val = row[4].strip()
                
                try:
                    target_slots.append({
                        "priority": int(priority),
                        "day": day,
                        "time_slot": format_time_slot(time_val)
                    })
                except ValueError:
                    continue
        target_slots.sort(key=lambda x: x['priority'])
        
        return user_id, user_pw, rent_url, target_slots, target_hour, target_minute, target_second
    except Exception as e:
        print(f"❌ Google Sheets 연동 중 문제 발생: {e}")
        return '', '', '', [], 0, 0, 0


# ======================= 메인 자동화 로직 =======================

async def run_automation():
    USER_ID, USER_PW, RENT_URL, target_slots, target_hour, target_minute, target_second = await read_sheet_data()
    
    if not (USER_ID and USER_PW and RENT_URL and target_slots):
        print("🚨 자동화에 필요한 필수 정보가 부족하여 프로그램을 종료합니다.")
        return

    print(f"✅ Google Sheets에서 {len(target_slots)}개 슬롯과 예약 시간({target_hour:02d}:{target_minute:02d}:{target_second:02d}) 설정을 불러왔습니다.")

    # 0. 시간 대기 로직 설정
    current_time = datetime.now()
    TARGET_TIME = current_time.replace(hour=target_hour, minute=target_minute, second=target_second, microsecond=0)
    wait_seconds = (TARGET_TIME - current_time).total_seconds()
    
    # 목표 시간이 이미 지나지 않았는지 확인 (넉넉히 1분 이내로만 허용)
    if wait_seconds < -60:
        print(f"\n🚨 경고: 예약 시작 시간이 너무 많이 지났습니다. ({-wait_seconds:.2f}초 전) Google Sheets의 시간을 다시 설정해주세요.")
        return

    
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False) 
        page = await browser.new_page()

        # 팝업 핸들러 설정
        page.on("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
        
        # 1. 로그인 (미리 완료)
        print("\n1. 브라우저 실행 및 로그인 페이지 접속...")
        await page.goto(LOGIN_URL)
        await page.fill("body > div.fr_body > div.con_bx > div > div > form > div > div.page_login_form.clbx > div > div:nth-child(1) > ul > li:nth-child(1) > input", USER_ID)
        await page.fill("body > div.fr_body > div.con_bx > div > div > form > div > div.page_login_form.clbx > div > div:nth-child(1) > ul > li:nth-child(2) > input", USER_PW)
        async with page.expect_navigation():
            await page.click("body > div.fr_body > div.con_bx > div > div > form > div > div.page_login_form.clbx > div > div:nth-child(2) > input")
        print("✅ 로그인 완료. 창은 열린 상태로 유지됩니다.")

        # 2. 지정된 시간까지 대기
        if wait_seconds > 0:
            print(f"\n⏰ 예약 시작 시간 ({TARGET_TIME.strftime('%Y-%m-%d %H:%M:%S')})까지 대기합니다. 남은 시간: {wait_seconds:.2f}초")
            await asyncio.sleep(wait_seconds)
            print("🚀 예약 시작 시간 도달! 즉시 예약 페이지로 이동합니다.")
        elif wait_seconds > -1: # 1초 이내로 지났다면 즉시 실행
            print("\n⚠️ 예약 시작 시간이 이미 지났습니다. 즉시 예약 시도를 시작합니다.")
        
        # 3. 예약 달력 페이지 이동 및 경쟁 시작
        print(f"3. 예약 달력 페이지 ({RENT_URL})로 이동...")
        
        # RENT_URL로 이동 시 발생하는 로딩이 끝날 때까지 기다립니다.
        await page.goto(RENT_URL) 
        
        # 4. 예약 슬롯 클릭 시도
        found_and_clicked = False
        print("\n4. 예약 가능 슬롯을 우선순위에 따라 확인 및 클릭합니다...")
        for i, slot in enumerate(target_slots):
            target_day = slot['day']
            target_time_slot = slot['time_slot']
            priority = slot['priority']
            
            day_cell_selector = f"tbody > tr:nth-child(n+2) > td:has(h6:has-text('{target_day}'))"
            available_link_selector = (
                f"{day_cell_selector} li:has-text('{target_time_slot}'):not(:has(.status_e)) >> a:has-text('예약가능')"
            )
            available_link = page.locator(available_link_selector)
            
            if await available_link.is_visible():
                print(f"🎉 {priority}순위! {target_day}일 {target_time_slot} 슬롯 클릭 및 팝업 '확인'을 눌렀습니다.")
                await available_link.click()
                try:
                    await page.wait_for_load_state('load', timeout=10000)
                except TimeoutError:
                    pass
                found_and_clicked = True
                break

        # 5. 예약 성공 후 이용 동의 클릭 및 캡차 위치로 스크롤
        if found_and_clicked:
            print("\n5. 이용 동의 체크박스 클릭 및 캡차 위치로 이동...")
            
            # 이용 동의 체크박스 클릭
            await page.check(CHECKBOX_SELECTOR_1)
            await page.check(CHECKBOX_SELECTOR_2)
            print("✅ 이용 동의 체크박스 2개 클릭 완료.")
            
            # 캡차 입력 필드 위치로 스크롤
            captcha_input_locator = page.locator(CAPTCHA_INPUT_SELECTOR)
            if await captcha_input_locator.is_visible():
                 await captcha_input_locator.scroll_into_view_if_needed()
                 print("✅ 캡차 입력 필드 위치로 스크롤 완료.")
            
            # --- 수동 조작 대기 ---
            print("\n=======================================================")
            print("🚨 자동화 중단 지점: 캡차 문자를 직접 입력해주세요.")
            print("   1. 화면의 캡차 문자를 확인하고 입력 필드에 채웁니다.")
            print("   2. 페이지 하단의 '신청하기' 버튼을 직접 클릭하여 예약을 완료합니다.")
            print("   3. 예약 완료 후, 이 터미널에서 Ctrl+C를 눌러 프로그램을 종료하세요.")
            print("=======================================================")
            
            # 무한 대기
            try:
                await page.wait_for_timeout(600000) 
            except Exception:
                pass

        else:
            print("\n🚨 중요: 지정된 모든 우선순위 날짜/시간 슬롯이 '예약완료' 상태입니다. 자동화를 종료합니다.")
            
        await browser.close()

if __name__ == "__main__":
    asyncio.run(run_automation())