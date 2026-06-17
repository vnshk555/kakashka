from langchain_openai import ChatOpenAI

from config import OPENROUTER_API_KEY


def create_llm():
    return ChatOpenAI(
        model="deepseek/deepseek-v4-flash",
        base_url="https://openrouter.ai/api/v1",
        api_key=OPENROUTER_API_KEY,
        temperature=0,
    )