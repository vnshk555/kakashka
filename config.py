from dotenv import load_dotenv
import os

load_dotenv()

OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")

SEARX_URL = os.getenv(
    "SEARX_URL",
    "http://localhost:8080"
)

MAX_RESULTS = 5
MAX_TEXT_LENGTH = 5000
