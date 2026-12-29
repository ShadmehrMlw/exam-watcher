import argparse
import json
import logging
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

try:
    import winsound
except ImportError:
    winsound = None

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
LOG_PATH = BASE_DIR / "watcher.log"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class ShoppingPanelParser(HTMLParser):
    """Extracts the shopping/availability panel and page title from Sampa CMS pages."""

    def __init__(self) -> None:
        super().__init__()
        self.in_title = False
        self.title_parts: list[str] = []

        self.in_shopping_panel = False
        self.shopping_depth = 0
        self.found_shopping_panel = False
        self.shopping_text_parts: list[str] = []
        self.shopping_ids: list[str] = []
        self.shopping_classes: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_dict = {k.lower(): (v or "") for k, v in attrs}
        tag_lower = tag.lower()

        if tag_lower == "title":
            self.in_title = True

        if not self.in_shopping_panel:
            elem_id = attr_dict.get("id", "")
            elem_class = attr_dict.get("class", "")
            if elem_id.endswith("_pnlShopping") or "shoppingWrap" in elem_class:
                self.in_shopping_panel = True
                self.found_shopping_panel = True
                self.shopping_depth = 1
                self.shopping_ids.append(elem_id)
                self.shopping_classes.append(elem_class)
        else:
            if tag_lower not in {"br", "hr", "img", "input", "meta", "link"}:
                self.shopping_depth += 1
            if attr_dict.get("id"):
                self.shopping_ids.append(attr_dict["id"])
            if attr_dict.get("class"):
                self.shopping_classes.append(attr_dict["class"])
            if tag_lower == "input" and attr_dict.get("value"):
                self.shopping_text_parts.append(attr_dict["value"])

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower == "title":
            self.in_title = False

        if self.in_shopping_panel:
            if tag_lower not in {"br", "hr", "img", "input", "meta", "link"}:
                self.shopping_depth -= 1
                if self.shopping_depth <= 0:
                    self.in_shopping_panel = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)
        if self.in_shopping_panel:
            cleaned = data.strip()
            if cleaned:
                self.shopping_text_parts.append(cleaned)

    @property
    def page_title(self) -> str:
        return " ".join("".join(self.title_parts).split())

    @property
    def shopping_text(self) -> str:
        return " ".join(self.shopping_text_parts)


def setup_logging() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.FileHandler(LOG_PATH, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def load_config() -> dict:
    config: dict = {
        "url": "https://www.sepano-ac.ir/fa/product/view/360/%d9%be%db%8c%d8%b4-%d8%ab%d8%a8%d8%aa-%d9%86%d8%a7%d9%85-%d9%88-%d9%be%d8%b1%d8%af%d8%a7%d8%ae%d8%aa-%d8%a7%d9%88%d9%84-%d9%87%d8%b2%db%8c%d9%86%d9%87-%d8%a2%d8%b2%d9%85%d9%88%d9%86-%d8%aa%d8%b3%d8%aa-%d8%af%d8%a7%d9%81-%d8%af%db%8c%d8%ac%db%8c%d8%aa%d8%a7%d9%84-%db%b1%db%b2-%d8%a7%d8%b3%d9%81%d9%86%d8%af-%db%b1%db%b4%db%b0%db%b5",
        "check_interval_seconds": 300,
        "open_browser_on_available": sys.platform == "win32",
        "play_alarm_sound": sys.platform == "win32",
        "show_windows_notification": sys.platform == "win32",
        "telegram_bot_token": "",
        "telegram_chat_id": "",
        "telegram_proxy": "",
    }
    if CONFIG_PATH.exists():
        with CONFIG_PATH.open("r", encoding="utf-8") as f:
            config.update(json.load(f))

    if os.environ.get("EXAM_URL"):
        config["url"] = os.environ["EXAM_URL"].strip()
    if os.environ.get("TELEGRAM_BOT_TOKEN"):
        config["telegram_bot_token"] = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    if os.environ.get("TELEGRAM_CHAT_ID"):
        config["telegram_chat_id"] = os.environ["TELEGRAM_CHAT_ID"].strip()
    if os.environ.get("TELEGRAM_PROXY"):
        config["telegram_proxy"] = os.environ["TELEGRAM_PROXY"].strip()

    if sys.platform != "win32":
        config["open_browser_on_available"] = False
        config["play_alarm_sound"] = False
        config["show_windows_notification"] = False

    return config


def fetch_page(url: str, timeout: int = 25) -> str:
    parsed = urllib.parse.urlsplit(url)
    safe_path = urllib.parse.quote(urllib.parse.unquote(parsed.path), safe="/:@!$&'()*+,;=-._~")
    safe_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, safe_path, parsed.query, parsed.fragment))
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8,en;q=0.7",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def check_availability(url: str) -> tuple[str, str, str]:
    """
    Returns (status, details, page_title):
      status in {"OUT_OF_STOCK", "AVAILABLE", "UNKNOWN"}
    """
    html = fetch_page(url)
    parser = ShoppingPanelParser()
    parser.feed(html)

    title = parser.page_title or "صفحه آزمون"
    if not parser.found_shopping_panel:
        return "UNKNOWN", "بخش وضعیت خرید (pnlShopping) در صفحه پیدا نشد.", title

    text = parser.shopping_text
    all_ids = " ".join(parser.shopping_ids).lower()
    all_classes = " ".join(parser.shopping_classes).lower()

    out_of_stock_markers = (
        "lbloutofstock" in all_ids
        or "outofstock" in all_classes
        or "ظرفیت تکمیل" in text
        or "تکمیل ظرفیت" in text
        or "ناموجود" in text
    )

    add_to_cart_markers = (
        "افزودن به سبد" in text
        or "سبد خرید" in text
        or "addtocart" in all_ids
        or "addtocart" in all_classes
        or "btnadd" in all_ids
    )

    if add_to_cart_markers and not out_of_stock_markers:
        return "AVAILABLE", f"دکمه خرید فعال شد! متن بخش خرید: {text}", title

    if out_of_stock_markers:
        return "OUT_OF_STOCK", text or "ظرفیت تکمیل شده است", title

    if text:
        return "AVAILABLE", f"وضعیت از تکمیل ظرفیت خارج شد! متن جدید: {text}", title

    return "UNKNOWN", "بخش خرید خالی بود.", title


def play_alarm() -> None:
    if winsound is None:
        return
    try:
        for _ in range(4):
            winsound.Beep(1100, 280)
            winsound.Beep(1500, 320)
            time.sleep(0.15)
    except Exception as exc:
        logging.warning("پخش صدای آلارم ناموفق بود: %s", exc)


def show_windows_popup(title: str, message: str) -> None:
    ps_script = (
        "Add-Type -AssemblyName PresentationFramework; "
        f"[System.Windows.MessageBox]::Show({json.dumps(message)}, {json.dumps(title)}, 'OK', 'Information') | Out-Null"
    )
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as exc:
        logging.warning("نمایش پنجره هشدار ویندوز ناموفق بود: %s", exc)


def fetch_recent_chat_ids(token: str, proxy: str = "") -> list[str]:
    if not token:
        return []

    api_url = f"https://api.telegram.org/bot{token}/getUpdates"
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)

    try:
        with opener.open(api_url, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception as exc:
        logging.warning("خطا در خواندن لیست کاربران اخیر ربات: %s", exc)
        return []

    ids: list[str] = []
    for item in data.get("result", []):
        msg = item.get("message") or item.get("edited_message") or item.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if "id" in chat:
            cid = str(chat["id"])
            if cid not in ids:
                ids.append(cid)
    return ids


def send_telegram_message(token: str, chat_id: str, text: str, proxy: str = "") -> bool:
    if not token:
        return False

    recipients: list[str] = []
    for raw in str(chat_id or "").split(","):
        cleaned = raw.strip()
        if cleaned and cleaned not in recipients:
            recipients.append(cleaned)

    for recent_id in fetch_recent_chat_ids(token, proxy):
        if recent_id not in recipients:
            recipients.append(recent_id)

    if not recipients:
        logging.warning("هیچ گیرنده‌ای برای تلگرام پیدا نشد.")
        return False

    api_url = f"https://api.telegram.org/bot{token}/sendMessage"
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)

    any_sent = False
    for target_id in recipients:
        payload = urllib.parse.urlencode(
            {
                "chat_id": target_id,
                "text": text,
                "disable_web_page_preview": "false",
            }
        ).encode("utf-8")
        req = urllib.request.Request(api_url, data=payload, method="POST")
        try:
            with opener.open(req, timeout=20) as resp:
                if resp.status == 200:
                    logging.info("پیام تلگرام با موفقیت به %s ارسال شد.", target_id)
                    any_sent = True
                else:
                    logging.warning("پاسخ غیرمنتظره از تلگرام برای %s: HTTP %s", target_id, resp.status)
        except Exception as exc:
            logging.error("خطا در ارسال پیام تلگرام به %s: %s", target_id, exc)
    return any_sent


def notify_user(config: dict, title: str, details: str, open_browser: bool = True) -> None:
    url = config["url"]
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    message = (
        "ظرفیت آزمون باز شد!\n\n"
        f"عنوان: {title}\n"
        f"وضعیت: {details}\n"
        f"زمان: {now_str}\n"
        f"لینک: {url}"
    )

    logging.info("🚨 هشدار فعال‌سازی ظرفیت: %s", details)

    if config.get("telegram_bot_token"):
        send_telegram_message(
            token=config["telegram_bot_token"].strip(),
            chat_id=str(config.get("telegram_chat_id", "")).strip(),
            text=message,
            proxy=config.get("telegram_proxy", "").strip(),
        )

    if config.get("show_windows_notification", True):
        show_windows_popup("ظرفیت آزمون باز شد!", message)

    if open_browser and config.get("open_browser_on_available", True):
        try:
            webbrowser.open(url)
        except Exception as exc:
            logging.warning("باز کردن مرورگر ناموفق بود: %s", exc)

    if config.get("play_alarm_sound", True):
        play_alarm()


def fetch_telegram_chat_id(token: str, proxy: str = "") -> str | None:
    if not token:
        logging.error("ابتدا telegram_bot_token را در config.json وارد کنید.")
        return None

    api_url = f"https://api.telegram.org/bot{token}/getUpdates"
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)

    try:
        with opener.open(api_url, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception as exc:
        logging.error("خطا در اتصال به تلگرام (از وصل بودن VPN یا تنظیم telegram_proxy مطمئن شوید): %s", exc)
        return None

    results = data.get("result", [])
    for item in reversed(results):
        msg = item.get("message") or item.get("edited_message") or {}
        chat = msg.get("chat") or {}
        if "id" in chat:
            return str(chat["id"])

    logging.warning("هیچ پیامی پیدا نشد! ابتدا وارد ربات خود شوید، روی Start بزنید و یک پیام (مثل سلام) بفرستید، سپس دوباره اجرا کنید.")
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="ربات پایش باز شدن ظرفیت آزمون سپانو")
    parser.add_argument("--once", action="store_true", help="فقط یک بار چک کند و خارج شود")
    parser.add_argument("--checks", type=int, default=0, help="تعداد دفعات چک قبل از خروج (0 یعنی بی‌نهایت)")
    parser.add_argument("--interval", type=int, default=0, help="فاصله بین چک‌ها به ثانیه (جایگزین config.json)")
    parser.add_argument("--test-alert", action="store_true", help="تست هشدار (صدا، پاپ‌آپ و تلگرام)")
    parser.add_argument("--get-chat-id", action="store_true", help="دریافت خودکار Chat ID از آخرین پیام ارسال‌شده به ربات")
    args = parser.parse_args()

    setup_logging()
    config = load_config()
    url = config["url"]
    interval = max(15, args.interval if args.interval > 0 else int(config.get("check_interval_seconds", 60)))
    max_checks = 1 if args.once else max(0, args.checks)

    if args.get_chat_id:
        chat_id = fetch_telegram_chat_id(
            token=config.get("telegram_bot_token", "").strip(),
            proxy=config.get("telegram_proxy", "").strip(),
        )
        if chat_id:
            config["telegram_chat_id"] = chat_id
            with CONFIG_PATH.open("w", encoding="utf-8") as f:
                json.dump(config, f, ensure_ascii=False, indent=2)
            logging.info("✅ Chat ID پیدا شد (%s) و خودکار در config.json ذخیره شد!", chat_id)
        return

    if args.test_alert:
        logging.info("در حال اجرای تست هشدار...")
        notify_user(
            config,
            title="تست ربات پایش آزمون",
            details="این یک پیام آزمایشی برای اطمینان از کارکرد هشدارهاست.",
            open_browser=False,
        )
        return

    logging.info("شروع پایش صفحه آزمون (بازه چک: هر %d ثانیه)", interval)
    logging.info("لینک: %s", url)

    already_alerted = False
    check_count = 0

    while True:
        check_count += 1
        try:
            status, details, title = check_availability(url)
            if status == "AVAILABLE":
                logging.info("✅ وضعیت: موجود / قابل ثبت‌نام (%s)", details)
                if not already_alerted:
                    notify_user(config, title, details, open_browser=True)
                    already_alerted = True
                else:
                    logging.info("هشدار قبلاً ارسال شده است (همچنان در دسترس).")
                if max_checks > 0:
                    break
            elif status == "OUT_OF_STOCK":
                logging.info("⏳ وضعیت: تکمیل ظرفیت (%s)", details)
                already_alerted = False
            else:
                logging.warning("⚠️ وضعیت نامشخص: %s", details)
        except urllib.error.URLError as exc:
            logging.error("خطای شبکه هنگام بررسی صفحه: %s", exc)
        except Exception as exc:
            logging.exception("خطای غیرمنتظره: %s", exc)

        if max_checks > 0 and check_count >= max_checks:
            break

        time.sleep(interval)


if __name__ == "__main__":
    main()
