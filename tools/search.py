import requests

from langchain.tools import tool

from config import SEARX_URL, MAX_RESULTS

session = requests.Session()
session.trust_env = False


@tool
def search(query: str) -> str:
    """
    Выполняет поиск в интернете.
    """
    print("\n" + "=" * 80)
    print("SEARCH TOOL")
    print("=" * 80)

    print("QUERY:")
    print(query)
    response = session.get(
        f"{SEARX_URL}/search",
        params={
            "q": query,
            "format": "json"
        },
        timeout=20,
        headers={
            "User-Agent": "Mozilla/5.0"
        }
    )

    response.raise_for_status()

    data = response.json()
    results = data.get("results", [])[:MAX_RESULTS]


    if not results:
        return "Ничего не найдено."

    print("\nRESULT:")
    print(results)

    return "\n\n".join(
        f"Заголовок: {item.get('title')}\n"
        f"URL: {item.get('url')}"
        for item in results
    )
