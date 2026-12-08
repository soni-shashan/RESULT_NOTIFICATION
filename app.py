from playwright.sync_api import sync_playwright
import time
from datetime import datetime
import smtplib
from email.message import EmailMessage
import logging
import sys
import os
import json
from dotenv import load_dotenv
import ddddocr
from urllib.parse import urlparse, parse_qs
load_dotenv()

def get_env(key, default=""):
    """Read an environment variable and strip surrounding quotes (e.g. from Docker --env-file)."""
    val = os.environ.get(key, default).strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        val = val[1:-1].strip()
    return val

# ==== Configuration from environment ====
RESULT_URL = get_env("RESULT_URL", "https://support.charusat.edu.in/Uniexamresult/frmUniversityResult.aspx")
INSTITUTE_ID = get_env("INSTITUTE_ID", "1")
DEGREE_ID = get_env("DEGREE_ID", "155")
SEMESTER_ID = get_env("SEMESTER_ID", "7")
ENROLLMENT_NO = get_env("ENROLLMENT_NO", "23cs042")
BIRTH_DATE = get_env("BIRTH_DATE", "15/10/2005")
SENDER_EMAIL = get_env("SENDER_EMAIL", "lumbhanishashan1510@gmail.com")
RECIPIENT_EMAIL = get_env("RECIPIENT_EMAIL", "23cs042@charusat.edu.in")
CHECK_INTERVAL_SECONDS = int(get_env("CHECK_INTERVAL_SECONDS", "3600"))
TEST_MODE = get_env("TEST_MODE", "false").lower() in ("true", "1", "yes")
TEST_SCHEDULE_EXAM = get_env("TEST_SCHEDULE_EXAM", "")

# Configure logging to output to stdout
logging.basicConfig(
    stream=sys.stdout,
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)

def log(msg):
    logging.info(msg)
ocr = ddddocr.DdddOcr(show_ad=False)
# ==== Email function ====
def send_email(subject, body, to_email, html_body=None):
    msg = EmailMessage()
    msg.set_content(body)
    if html_body:
        msg.add_alternative(html_body, subtype='html')
    msg['Subject'] = subject
    msg['From'] = SENDER_EMAIL
    msg['To'] = to_email

    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465) as smtp:
            smtp.login(SENDER_EMAIL, get_env("EMAIL_PASSWORD"))
            smtp.send_message(msg)
        log("📧 Email sent successfully.")
    except Exception as e:
        log(f"❌ Failed to send email: {e}")

# ==== Saved options helpers ====
OPTIONS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "exam_options.json")

def load_saved_options():
    """Load the previously saved list of exam option values, or None if not saved yet."""
    if not os.path.exists(OPTIONS_FILE):
        return None
    with open(OPTIONS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_options(option_values):
    """Persist the list of exam option values to disk."""
    with open(OPTIONS_FILE, "w", encoding="utf-8") as f:
        json.dump(option_values, f, indent=2)

# ==== Exam checking function ====
def check_exam_schedule():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = browser.new_page()

        try:
            page.goto(RESULT_URL, timeout=60000)

            # Step-by-step selections
            page.select_option('select[name="ddlInst"]', INSTITUTE_ID)    # Institute
            page.wait_for_timeout(10000)

            page.select_option('select[name="ddlDegree"]', DEGREE_ID)     # Degree
            page.wait_for_timeout(10000)

            page.select_option('select[name="ddlSem"]', SEMESTER_ID)      # Semester
            page.wait_for_timeout(1500)

            # Extract all available exam options
            options = page.query_selector_all('#ddlScheduleExam option')
            current_options = []
            for opt in options:
                value = opt.get_attribute('value')
                text = opt.inner_text().strip()
                if value is not None:
                    current_options.append((value, text))

            if not current_options:
                log("⚠️ No exam options found on page.")
                return False

            current_values = [value for value, _ in current_options]

            if TEST_MODE:
                if not TEST_SCHEDULE_EXAM:
                    log("⚠️ TEST_MODE is enabled but TEST_SCHEDULE_EXAM is not set.")
                    return False
                target_options = [(v, t) for v, t in current_options if v == TEST_SCHEDULE_EXAM]
                if not target_options:
                    log(f"⚠️ TEST_SCHEDULE_EXAM '{TEST_SCHEDULE_EXAM}' not found in available options.")
                    return False
                log(f"🧪 TEST_MODE enabled: using ddlScheduleExam={TEST_SCHEDULE_EXAM}")
            else:
                saved_values = load_saved_options()

                if saved_values is None:
                    save_options(current_values)
                    log(f"💾 Initialized saved exam options list with {len(current_values)} options.")
                    return False

                target_options = [(value, text) for value, text in current_options if value not in saved_values]

            if target_options:
                for value, text in target_options:
                    log(f'✅ Exam Selected: {text} (value={value})')

                    # Select the target exam option
                    page.select_option("#ddlScheduleExam", value)
                    page.wait_for_timeout(1500)

                    # Enter enrollment number and date of birth
                    page.fill("#txtEnrNo", ENROLLMENT_NO)
                    page.fill("#txtBirthDate", BIRTH_DATE)
                    page.wait_for_function("""
                        () => {
                            const img = document.querySelector('#imgCaptcha');
                            if (!img) return false;
                            const src = img.get_attribute ? img.get_attribute('src') : img.getAttribute('src');
                            return src && src.includes('Captcha.ashx?t=') && img.complete && img.naturalWidth > 0;
                        }
                    """, timeout=10000)

                    page.wait_for_timeout(200)
                    
                    captcha_img = page.locator("#imgCaptcha")
                    captcha_img.wait_for(state="visible")
                    src = captcha_img.get_attribute("src")  # e.g., "Captcha.ashx?t=1796704977128"
                    print(f"Captured CAPTCHA timestamp token: {src}")
                    image_bytes = captcha_img.screenshot()
                    raw_text = ocr.classification(image_bytes)
                    captcha_code = "".join(raw_text.split())[:5]
                    print(f"Extracted Captcha: {captcha_code}")
                    page.fill("#txtCaptchaInput", captcha_code)
                    
                    page.click("#btnSearch")
                    log("🔍 Searching for SGPA...")

                    # Wait for SGPA element
                    page.wait_for_selector("#uclGrd1_lblSGPA", timeout=20000)
                    sgpa_element = page.query_selector("#uclGrd1_lblSGPA")
                    sgpa = sgpa_element.inner_text().strip()

                    log(f"🎓 SGPA found: {sgpa}")

                    html_output = page.content()

                    # Send full HTML result via email
                    send_email(
                        subject=f"🎓 SGPA Result for {ENROLLMENT_NO} ({text})",
                        body=f"Exam: {text}\nEnrollment: {ENROLLMENT_NO}\nSGPA: {sgpa}\nChecked at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                        to_email=RECIPIENT_EMAIL,
                        html_body=html_output
                    )

                if not TEST_MODE:
                    save_options(current_values)
                return True  # Done

            log("🔄 No new exam option found yet.")
            return False

        except Exception as e:
            log(f"❌ Error occurred: {str(e)}")
            return False

        finally:
            browser.close()

# ==== Run check every 1 hours ====
if __name__ == "__main__":
    try:
        while True:
            found = check_exam_schedule()
            if found:
                break
            log('restart...')
            time.sleep(CHECK_INTERVAL_SECONDS)
    except Exception as e:
        log(f"❌ Uncaught error: {e}")
        time.sleep(60)  # Retry after 1 minutes

