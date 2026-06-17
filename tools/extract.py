import json
import trafilatura
import logging
from bs4 import BeautifulSoup
from langchain.tools import tool

from config import MAX_TEXT_LENGTH
from tools.web_utils import (
    fetch_html,
    extract_tables,
    extract_lists,
    extract_json_ld
)

logger = logging.getLogger(__name__)
from tools.profile_site import profile_site
@tool
def extract_text(url: str) -> str:
    """
       Извлекает структурированную информацию с веб-страницы.

       Поддерживает HTML и PDF.
       Возвращает заголовок, основной текст, таблицы, списки и структурированные данные.
       Используй для получения общего содержимого страницы.
       """
    try:
        # Автоматически определяем стратегию загрузки
        profile = profile_site(url)
        use_fresh = profile.get("recommended_tool", "requests") != "requests"

        html = fetch_html(url, force_fresh_context=use_fresh)

        if not html:
            return "Не удалось загрузить страницу."

        soup = BeautifulSoup(html, "html.parser")

        title = ""
        if soup.title:
            title = soup.title.get_text(strip=True)

        tables = extract_tables(soup)
        lists_ = extract_lists(soup)
        json_ld = extract_json_ld(soup)

        # Пробуем trafilatura для основного текста
        main_text = trafilatura.extract(
            html,
            include_comments=False,
            include_tables=True
        )

        # Fallback: если trafilatura не дала текст, берём весь текст через BeautifulSoup
        if not main_text:
            logger.info("trafilatura returned empty, using BeautifulSoup get_text")
            main_text = soup.get_text(separator="\n", strip=True)

        parts = []

        if title:
            parts.append(f"TITLE:\n{title}")

        if tables:
            parts.append("\nTABLES:")
            for table in tables[:5]:
                for row in table[:30]:
                    parts.append(" | ".join(row))

        if lists_:
            parts.append("\nLISTS:")
            for lst in lists_[:10]:
                for item in lst[:20]:
                    parts.append(f"- {item}")

        if json_ld:
            parts.append("\nJSON-LD:")
            parts.append(json.dumps(json_ld[:3], ensure_ascii=False))

        if main_text:
            parts.append("\nMAIN TEXT:")
            parts.append(main_text)

        result = "\n".join(parts)

        return result[:MAX_TEXT_LENGTH]

    except Exception as e:
        logger.exception("Error in extract_text")
        return f"Ошибка: {e}"