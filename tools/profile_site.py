import requests
import random
from urllib.parse import urlparse
from typing import Dict
from bs4 import BeautifulSoup

from tools.web_utils import USER_AGENTS

SITE_PROFILE_CACHE: Dict[str, dict] = {}


def profile_site(url: str, force: bool = False) -> dict:
    domain = urlparse(url).netloc.lower()

    if not force and domain in SITE_PROFILE_CACHE:
        return SITE_PROFILE_CACHE[domain]

    profile = {
        "domain": domain,
        "requires_js": False,
        "cloudflare": False,
        "block_risk": "low",
        "recommended_tool": "requests",
        "details": {}
    }

    session = requests.Session()
    session.headers.update({
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9",
    })

    try:
        head_resp = session.head(url, timeout=5, allow_redirects=True)
        headers = head_resp.headers
        profile["details"]["status"] = head_resp.status_code
        profile["details"]["server"] = headers.get("Server", "")

        if any(h in headers for h in ["cf-ray", "cf-cache-status", "__cfduid"]):
            profile["cloudflare"] = True
        if "x-cdn" in headers or ("server" in headers and "cloudflare" in headers["server"].lower()):
            profile["cloudflare"] = True

        # Проверяем Content-Type
        content_type = headers.get("Content-Type", "").lower()
        if "text/html" not in content_type and "application/xhtml" not in content_type:
            # Если это не HTML, requests вряд ли обработает
            profile["requires_js"] = True

        get_resp = session.get(url, timeout=5, stream=True)
        chunk = get_resp.raw.read(102400)

        # Проверка на нечитаемые символы (бинарный контент)
        try:
            text = chunk.decode(get_resp.encoding or 'utf-8', errors='replace').lower()
            if '\ufffd' in text and len(text) < 500:  # много replacement characters
                profile["requires_js"] = True
        except UnicodeDecodeError:
            profile["requires_js"] = True
            text = ""

        # Блокировка / капча
        if any(w in text for w in [
            "captcha", "recaptcha", "hcaptcha", "cf-challenge",
            "access denied", "attention required", "robot check"
        ]):
            profile["block_risk"] = "high"

        # Эвристики JS
        if len(text.strip()) < 500 and ("<div id=" in text or "<script" in text):
            profile["requires_js"] = True
        if not text.strip() or len(text.strip()) < 300:
            profile["requires_js"] = True

        soup = BeautifulSoup(chunk, "html.parser")
        visible_text = soup.get_text(separator=" ", strip=True)
        if len(visible_text) < 100:
            profile["requires_js"] = True

        # Итоговая стратегия
        if profile["block_risk"] == "high":
            profile["recommended_tool"] = "playwright_fresh"
        elif profile["requires_js"] or profile["cloudflare"]:
            profile["recommended_tool"] = "playwright_shared"
        else:
            profile["recommended_tool"] = "requests"

    except Exception as e:
        profile["recommended_tool"] = "playwright_fresh"
        profile["details"]["error"] = str(e)

    SITE_PROFILE_CACHE[domain] = profile
    return profile