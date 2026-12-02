import re

from bs4 import BeautifulSoup

MAX_LLM_TEXT_LENGTH = 12_000
REMOVED_TAGS = ("script", "style", "nav", "footer", "svg")


def clean_html_for_llm(
    html: str,
    max_length: int = MAX_LLM_TEXT_LENGTH,
) -> str:
    if max_length < 1:
        raise ValueError("max_length must be greater than zero.")

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(REMOVED_TAGS):
        tag.decompose()

    text = soup.get_text(separator="\n", strip=True)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:max_length].rstrip()
