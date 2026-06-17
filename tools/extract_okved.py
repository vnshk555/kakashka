import json
import re

from bs4 import BeautifulSoup
from langchain.tools import tool

from tools.web_utils import (
    fetch_html,
    extract_tables,
    extract_json_ld,

)

OKVED_REGEX = (
    r"\b\d{2}"
    r"(?:\.\d{1,2}){1,2}"
    r"\b"
)

KEYWORDS = [
    "оквэд",
    "основной вид деятельности",
    "основной оквэд",
    "основная деятельность"
]





def collect_relevant_lines(text):

    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip()
    ]

    result = []

    for i, line in enumerate(lines):

        lower = line.lower()

        if any(
            keyword in lower
            for keyword in KEYWORDS
        ):

            start = max(0, i - 3)
            end = min(len(lines), i + 6)

            fragment = "\n".join(
                lines[start:end]
            )

            result.append(fragment)

    return result


def collect_okved_candidates(text):

    matches = re.finditer(
        OKVED_REGEX,
        text
    )

    candidates = []

    for match in matches:

        start = max(
            0,
            match.start() - 200
        )

        end = min(
            len(text),
            match.end() + 200
        )

        context = text[start:end]

        candidates.append({
            "code": match.group(),
            "context": context
        })

    return candidates

from tools.profile_site import profile_site
@tool
def extract_okved(url: str) -> str:
    """
        Извлекает коды ОКВЭД и их расшифровки с веб-страницы компании.

        Используй этот инструмент, когда нужно определить:
        - основной ОКВЭД компании
        - код ОКВЭД
        - основной вид деятельности организации
        - расшифровку ОКВЭД

        Инструмент анализирует страницу компании и возвращает только релевантный контекст.
        """
    try:
        profile = profile_site(url)
        use_fresh = profile.get("recommended_tool", "requests") != "requests"

        html = fetch_html(url, force_fresh_context=use_fresh)

        if not html:
            return json.dumps({"error": "Не удалось загрузить страницу"}, ensure_ascii=False)

        soup = BeautifulSoup(
            html,
            "html.parser"
        )

        text = soup.get_text(
            "\n",
            strip=True
        )

        tables = extract_tables(soup)

        json_ld = extract_json_ld(soup)

        relevant_fragments = (
            collect_relevant_lines(text)
        )

        candidates = (
            collect_okved_candidates(text)
        )

        result = {
            "relevant_fragments":
                relevant_fragments[:20],

            "okved_candidates":
                candidates[:20],

            "tables":
                tables[:5],

            "json_ld":
                json_ld[:3]
        }

        return json.dumps(
            result,
            ensure_ascii=False,
            indent=2
        )

    except Exception as e:

        return json.dumps(
            {
                "error": str(e)
            },
            ensure_ascii=False
        )