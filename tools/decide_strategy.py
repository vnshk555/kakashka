from langchain.tools import tool
from tools.profile_site import profile_site


@tool
def decide_fetch_strategy(url: str) -> str:
    """
    Сообщает, каким способом лучше загружать страницу.
    Возвращает одну из стратегий: "requests", "playwright_shared", "playwright_fresh".
    Используй перед тем, как вызывать extract_text или extract_okved, если не уверен.
    """
    profile = profile_site(url)
    return profile["recommended_tool"]