import json
import logging
import time
import re
import os
import atexit
import random
import math
import threading
import io
import uuid
import shutil
import pickle
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Dict, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from patchright.sync_api import (
    sync_playwright,
    TimeoutError as PlaywrightTimeoutError,
)

# PDF support
try:
    from pypdf import PdfReader

    PDF_SUPPORT = True
except ImportError:
    PDF_SUPPORT = False
    logging.warning("pypdf not installed. PDF extraction disabled.")

logger = logging.getLogger(__name__)

# ═══════════════════════════════════════════
# Настройки
# ═══════════════════════════════════════════
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Safari/537.36",
]

REQUEST_TIMEOUT = 10
PLAYWRIGHT_TIMEOUT = 30000
REQUEST_RETRIES = 3
PLAYWRIGHT_RETRIES = 2

SEARCH_ENGINE_MIN_DELAY = 5.0
SEARCH_ENGINE_MAX_DELAY = 15.0

BLOCK_PATTERNS = [
    "captcha", "cf-challenge", "cloudflare", "verify you are human",
    "attention required", "access denied", "robot check", "security check",
    "blocked", "/cdn-cgi/", "please enable javascript", "recaptcha", "hcaptcha",
]

# ═══════════════════════════════════════════
# Дисковое кэширование HTML
# ═══════════════════════════════════════════
CACHE_DIR = "cache"
os.makedirs(CACHE_DIR, exist_ok=True)


class PageCache:
    def __init__(self, ttl_minutes: int = 60, max_size: int = 200):
        self.ttl = timedelta(minutes=ttl_minutes)
        self.max_size = max_size
        self.cache: Dict[str, tuple] = {}
        self._load_from_disk()

    def _load_from_disk(self):
        path = os.path.join(CACHE_DIR, "html_cache.pkl")
        if os.path.exists(path):
            try:
                with open(path, "rb") as f:
                    self.cache = pickle.load(f)
                self._cleanup()
            except Exception:
                logger.exception("Failed to load page cache from disk")

    def _save_to_disk(self):
        path = os.path.join(CACHE_DIR, "html_cache.pkl")
        with open(path, "wb") as f:
            pickle.dump(self.cache, f)

    def _cleanup(self):
        now = datetime.now()
        expired = [url for url, (_, ts) in self.cache.items() if now - ts > self.ttl]
        for url in expired:
            del self.cache[url]
        if len(self.cache) > self.max_size:
            sorted_items = sorted(self.cache.items(), key=lambda x: x[1][1])
            for url, _ in sorted_items[: len(self.cache) - self.max_size]:
                del self.cache[url]

    def get(self, url: str) -> Optional[str]:
        if url in self.cache:
            html, timestamp = self.cache[url]
            if datetime.now() - timestamp <= self.ttl:
                return html
            else:
                del self.cache[url]
        return None

    def set(self, url: str, html: str):
        self.cache[url] = (html, datetime.now())
        if len(self.cache) > self.max_size * 1.2:
            self._cleanup()
        self._save_to_disk()


html_cache = PageCache(ttl_minutes=30)

# ═══════════════════════════════════════════
# Управление задержками
# ═══════════════════════════════════════════
RATE_LOCK = threading.Lock()
_last_global_time = 0


def wait_rate_limit(url: str = None):
    global _last_global_time
    with RATE_LOCK:
        now = time.time()
        if url and is_search_engine(url):
            delay = random.uniform(SEARCH_ENGINE_MIN_DELAY, SEARCH_ENGINE_MAX_DELAY)
            logger.info(f"Search engine delay: {delay:.2f}s for {url}")
        else:
            delay = 1.5 + random.uniform(0, 2.5)
            logger.info(f"Standard delay: {delay:.2f}s")

        next_allowed = _last_global_time + delay
        if now < next_allowed:
            sleep_time = next_allowed - now
            logger.info(f"RATE LIMIT: sleeping {sleep_time:.2f}s")
            time.sleep(sleep_time)
        _last_global_time = time.time()


def is_search_engine(url: str) -> bool:
    domain = re.search(r"https?://(?:www\.)?([^/]+)", url)
    if not domain:
        return False
    host = domain.group(1).lower()
    search_domains = [
        "google.com", "google.ru", "bing.com", "yahoo.com",
        "duckduckgo.com", "startpage.com", "brave.com",
        "yandex.ru", "wikipedia.org", "web.archive.org",
    ]
    return any(host.endswith(d) for d in search_domains)


# ═══════════════════════════════════════════
# Requests‑сессия (fallback)
# ═══════════════════════════════════════════
def get_fresh_session():
    s = requests.Session()
    s.headers.update({
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    })
    return s


_requests_session = get_fresh_session()


def rotate_session():
    global _requests_session
    _requests_session = get_fresh_session()
    logger.info("Requests session rotated (new UA)")


# ═══════════════════════════════════════════
# Patchright Browser Manager
# ═══════════════════════════════════════════
class PatchrightBrowserManager:
    def __init__(self):
        self.playwright = sync_playwright().start()
        self._shared_context = None
        self._lock = threading.Lock()
        atexit.register(self.cleanup)

    def _get_channel(self) -> str:
        if os.name == "nt":
            paths = [
                os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
                os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
            ]
            for p in paths:
                if os.path.exists(p):
                    return "chrome"
        else:
            if shutil.which("google-chrome") or shutil.which("chrome"):
                return "chrome"
        return "chromium"

    def get_shared_context(self):
        with self._lock:
            if self._shared_context is not None:
                try:
                    page = self._shared_context.new_page()
                    page.close()
                    return self._shared_context
                except Exception:
                    logger.warning("Shared context is dead, reinitializing...")
                    self._shared_context = None

            profile_dir = os.path.join(os.getcwd(), "browser_data", "shared")
            os.makedirs(profile_dir, exist_ok=True)

            self._shared_context = self.playwright.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                channel=self._get_channel(),
                headless=True,
                args=[
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--window-size=1920,1080",
                ],
                viewport={"width": 1920, "height": 1080},
                locale="ru-RU",
                timezone_id="Europe/Moscow",
            )
            logger.info(f"Shared persistent context created (profile: {profile_dir})")
            return self._shared_context

    @contextmanager
    def fresh_context(self, **overrides):
        temp_id = str(uuid.uuid4())[:8]
        profile_dir = os.path.join(os.getcwd(), "browser_data", f"temp_{temp_id}")
        os.makedirs(profile_dir, exist_ok=True)

        viewport = overrides.get("viewport", {
            "width": random.choice([1280, 1366, 1440, 1680, 1920]),
            "height": random.choice([720, 768, 900, 1050, 1080]),
        })
        locale = overrides.get("locale", random.choice(["ru-RU", "en-US", "en-GB", "de-DE"]))
        timezone = overrides.get("timezone_id", random.choice([
            "Europe/Moscow", "Europe/London", "America/New_York", "Asia/Tokyo",
        ]))
        user_agent = overrides.get("user_agent", random.choice(USER_AGENTS))

        context = None
        try:
            context = self.playwright.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                channel=self._get_channel(),
                headless=False,
                viewport=viewport,
                locale=locale,
                timezone_id=timezone,
                user_agent=user_agent,
            )
            logger.info(f"Fresh context created (UA={user_agent[:30]}..., locale={locale})")
            yield context
        finally:
            if context:
                try:
                    context.close()
                except Exception:
                    pass
            try:
                shutil.rmtree(profile_dir, ignore_errors=True)
            except Exception:
                pass
            logger.info(f"Fresh context closed and profile removed: {profile_dir}")

    def cleanup(self):
        with self._lock:
            if self._shared_context:
                try:
                    self._shared_context.close()
                except Exception:
                    pass
                self._shared_context = None
        try:
            self.playwright.stop()
        except Exception:
            pass
        logger.info("Patchright browser manager shutdown complete")


browser_manager = PatchrightBrowserManager()

# ═══════════════════════════════════════════
# Профилирование сайта (автоматический выбор стратегии)
# ═══════════════════════════════════════════
from tools.profile_site import profile_site


# ═══════════════════════════════════════════
# Проверки HTML
# ═══════════════════════════════════════════
def has_meaningful_text(html: str, min_words: int = 50) -> bool:
    if not html:
        return False
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "template"]):
        tag.decompose()
    text = soup.get_text(separator=" ", strip=True)
    return len(text.split()) >= min_words


def looks_like_block_page(html: str) -> bool:
    if not html:
        return False
    html_lower = html.lower()
    return any(pattern in html_lower for pattern in BLOCK_PATTERNS)


def looks_like_html(response: requests.Response) -> bool:
    content_type = response.headers.get("Content-Type", "").lower()
    return "text/html" in content_type or "application/xhtml+xml" in content_type or content_type == ""


# ═══════════════════════════════════════════
# PDF extraction
# ═══════════════════════════════════════════
def extract_pdf_text_from_bytes(content: bytes) -> str:
    if not PDF_SUPPORT:
        logger.warning("pypdf not installed, cannot extract PDF text")
        return ""
    try:
        reader = PdfReader(io.BytesIO(content))
        text_parts = []
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)
        return "\n".join(text_parts)
    except Exception as e:
        logger.error(f"PDF extraction error: {e}")
        return ""


def is_pdf_url(url: str) -> bool:
    """Проверяет, указывает ли URL на PDF-файл (по расширению с учётом параметров)."""
    path = urlparse(url).path.lower()
    return path.endswith('.pdf') or '.pdf?' in path


def _download_pdf(url: str) -> str:
    """Скачивает PDF и возвращает извлечённый текст или пустую строку."""
    try:
        rotate_session()
        wait_rate_limit(url=url)
        resp = _requests_session.get(url, timeout=REQUEST_TIMEOUT)
        if resp.status_code == 200 and "application/pdf" in resp.headers.get("Content-Type", ""):
            text = extract_pdf_text_from_bytes(resp.content)
            if text:
                html_cache.set(url, text)
                return text
            else:
                logger.warning("PDF extraction returned empty text")
        else:
            logger.warning(f"PDF download failed: status {resp.status_code}")
    except Exception as e:
        logger.warning(f"PDF request error: {e}")
    return ""


# ═══════════════════════════════════════════
# Имитация поведения человека
# ═══════════════════════════════════════════
def humanize_page_interaction(page, scroll_probability: float = 0.8):
    """
    Имитирует поведение человека на странице:
    - Движения мыши
    - Прокрутка с переменной скоростью
    - Случайные паузы
    - Иногда клики по пустому месту
    """
    viewport = page.viewport_size
    if not viewport:
        return

    width, height = viewport["width"], viewport["height"]

    for _ in range(random.randint(2, 5)):
        x = random.randint(100, width - 100)
        y = random.randint(100, height - 100)
        page.mouse.move(x, y, steps=random.randint(5, 15))
        time.sleep(random.uniform(0.1, 0.3))

    if random.random() < scroll_probability:
        scroll_steps = random.randint(2, 6)
        for step in range(scroll_steps):
            if step == 0 or random.random() < 0.9:
                delta_y = random.randint(100, 400)
            else:
                delta_y = -random.randint(50, 200)
            page.mouse.wheel(0, delta_y)
            pause = max(0.2, random.normalvariate(1.2, 0.4))
            time.sleep(pause)

    if random.random() < 0.15:
        x = random.randint(50, width - 50)
        y = random.randint(50, height - 50)
        page.mouse.click(x, y)
        time.sleep(random.uniform(0.2, 0.5))

    final_pause = max(0.5, random.normalvariate(3.0, 1.0))
    time.sleep(final_pause)


# ═══════════════════════════════════════════
# Загрузка страницы с эскалацией
# ═══════════════════════════════════════════
def fetch_html(url: str, force_fresh_context: bool = False) -> Optional[str]:
    """
    Загружает HTML страницы, используя многоуровневый подход:
    1. Requests (быстрый)
    2. Playwright через общий прогретый контекст
    3. Playwright через изолированный контекст
    """
    cached = html_cache.get(url)
    if cached is not None:
        logger.info(f"CACHE HIT: {url}")
        return cached

    logger.info(f"FETCH URL: {url}")

    # Проверяем, не PDF ли это (по Content-Type), только если не принудительно не fresh
    if not force_fresh_context:
        try:
            head_resp = _requests_session.head(url, timeout=5, allow_redirects=True)
            content_type = head_resp.headers.get('Content-Type', '').lower()
            if 'application/pdf' in content_type:
                logger.info("PDF detected via Content-Type header")
                return _download_pdf(url)
        except Exception:
            pass

    # PDF по расширению
    if is_pdf_url(url):
        logger.info("PDF detected, downloading via requests")
        return _download_pdf(url)

    # Определяем стратегию
    if force_fresh_context:
        strategy = "playwright_fresh"
    else:
        try:
            profile = profile_site(url)
            strategy = profile.get("recommended_tool", "requests")
            logger.info(f"Strategy for {url}: {strategy} (requires_js={profile.get('requires_js')}, cloudflare={profile.get('cloudflare')})")
        except Exception as e:
            logger.warning(f"Profile failed, falling back to playwright_fresh: {e}")
            strategy = "playwright_fresh"

    # Этап 1: requests
    if strategy == "requests":
        for attempt in range(REQUEST_RETRIES):
            try:
                rotate_session()
                wait_rate_limit(url=url)
                response = _requests_session.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=True)
                response.encoding = response.apparent_encoding or response.encoding or "utf-8"
                html = response.text

                if (response.ok and looks_like_html(response) and
                    not looks_like_block_page(html) and has_meaningful_text(html)):
                    logger.info(f"REQUESTS SUCCESS ({attempt + 1}): {url}")
                    html_cache.set(url, html)
                    return html

                logger.warning(f"REQUESTS SKIPPED (attempt={attempt + 1} status={response.status_code})")
            except requests.RequestException as e:
                logger.warning(f"REQUESTS ERROR (attempt={attempt + 1}): {e}")
            time.sleep(2 ** attempt)
            if attempt == REQUEST_RETRIES - 1:
                logger.info("Requests failed, escalating to shared browser context")
                strategy = "playwright_shared"

    # Этап 2: Playwright shared context
    if strategy == "playwright_shared":
        context = browser_manager.get_shared_context()
        html = _fetch_with_context(context, url, humanize=True)
        if html:
            if looks_like_block_page(html):
                logger.warning("Shared context returned block page, escalating to fresh context")
                strategy = "playwright_fresh"
            else:
                html_cache.set(url, html)
                return html
        else:
            logger.warning("Shared context failed, escalating to fresh context")
            strategy = "playwright_fresh"

    # Этап 3: Playwright fresh isolated context
    if strategy == "playwright_fresh":
        with browser_manager.fresh_context() as context:
            html = _fetch_with_context(context, url, humanize=True)
            if html and not looks_like_block_page(html):
                html_cache.set(url, html)
                return html
            else:
                logger.error("Fresh context also failed or blocked")

    return None


def _fetch_with_context(context, url: str, humanize: bool = True) -> Optional[str]:
    for attempt in range(PLAYWRIGHT_RETRIES):
        page = None
        try:
            page = context.new_page()
            wait_rate_limit(url=url)
            page.goto(url, wait_until="domcontentloaded", timeout=PLAYWRIGHT_TIMEOUT)

            if humanize:
                humanize_page_interaction(page, scroll_probability=0.7)
            else:
                page.wait_for_timeout(random.randint(2000, 6000))

            html = page.content()

            # Проверка качества
            quality_ok = html and not looks_like_block_page(html) and has_meaningful_text(html)

            if quality_ok:
                logger.info(f"PLAYWRIGHT SUCCESS (attempt={attempt + 1} size={len(html)})")
                html_cache.set(url, html)
                return html

            logger.warning("Playwright page did not pass quality checks")
        except PlaywrightTimeoutError:
            logger.warning(f"PLAYWRIGHT TIMEOUT (attempt={attempt + 1})")
        except Exception as e:
            logger.warning(f"PLAYWRIGHT ERROR (attempt={attempt + 1}): {e}")
        finally:
            if page:
                try:
                    page.close()
                except Exception:
                    pass

        time.sleep(random.randint(5, 15) if is_search_engine(url) else random.randint(2, 8))

    logger.error(f"FAILED TO FETCH: {url}")
    return None


# ═══════════════════════════════════════════
# Вспомогательные функции для парсинга
# ═══════════════════════════════════════════
def extract_tables(soup):
    tables = []
    for table in soup.find_all("table"):
        rows = []
        for tr in table.find_all("tr"):
            cells = [cell.get_text(" ", strip=True) for cell in tr.find_all(["th", "td"])]
            if cells:
                rows.append(cells)
        if rows:
            tables.append(rows)
    return tables


def extract_lists(soup):
    result = []
    for lst in soup.find_all(["ul", "ol"]):
        items = [li.get_text(" ", strip=True) for li in lst.find_all("li")]
        items = [i for i in items if i]
        if items:
            result.append(items)
    return result


def extract_json_ld(soup):
    result = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            result.append(json.loads(script.string))
        except Exception:
            pass
    return result


# ═══════════════════════════════════════════
# Инициализация при старте
# ═══════════════════════════════════════════
def startup_warmup():
    logger.info("Starting initial browser warmup...")
    try:
        browser_manager.get_shared_context()
        logger.info("Warmup completed successfully")
    except Exception as e:
        logger.error(f"Initial warmup FAILED: {e}")


startup_warmup()