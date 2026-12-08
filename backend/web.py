"""The web tools: fetch_url reads a page as text, web_search searches DuckDuckGo."""

import ipaddress
import socket
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

import httpx

from backend.workspace import cut_off

FETCH_TIMEOUT = 15  # seconds
MAX_FETCH_BYTES = 2_000_000
MAX_REDIRECTS = 5
SEARCH_URL = "https://html.duckduckgo.com/html/"
MAX_SEARCH_RESULTS = 8
SKIPPED_HTML_TAGS = {"script", "style", "noscript", "svg", "template"}
BLOCK_HTML_TAGS = {
    "p", "div", "br", "li", "tr", "pre", "table", "ul", "ol", "blockquote", "title",
    "section", "article", "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6",
}


class PageText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in SKIPPED_HTML_TAGS:
            self.skipping += 1
        elif tag in BLOCK_HTML_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED_HTML_TAGS:
            self.skipping = max(0, self.skipping - 1)
        elif tag in BLOCK_HTML_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = PageText()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


def check_url(url: str) -> None:
    """Raises ValueError unless the URL is http(s) on a public address."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("only http and https URLs work.")
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(parts.hostname, None)}
    except socket.gaierror:
        raise ValueError(f"could not find {parts.hostname}.")
    if not all(ipaddress.ip_address(address.split("%")[0]).is_global for address in addresses):
        raise ValueError(f"{parts.hostname} is a local or private address.")


def fetch_url(url: str) -> str:
    """Read a web page as text."""
    try:
        for _ in range(MAX_REDIRECTS + 1):
            check_url(url)
            with httpx.stream("GET", url, timeout=FETCH_TIMEOUT, headers={"User-Agent": "Forgeline"}) as response:
                if response.is_redirect:
                    url = str(response.url.join(response.headers["location"]))
                    continue
                kind = response.headers.get("content-type", "")
                if kind and not kind.startswith("text/") and "json" not in kind and "xml" not in kind:
                    return f"Error: {url} is not a text page ({kind})."
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_FETCH_BYTES:
                        break
                text = bytes(body[:MAX_FETCH_BYTES]).decode(response.encoding or "utf-8", errors="replace")
                if "html" in kind:
                    text = html_to_text(text)
                return f"Status {response.status_code}\n{cut_off(text or '(empty page)')}"
        return "Error: too many redirects."
    except httpx.HTTPError as error:
        return f"Error: could not fetch {url}: {error}"


class SearchResults(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict] = []
        self.field = ""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attributes = dict(attrs)
        classes = (attributes.get("class") or "").split()
        if tag == "a" and "result__a" in classes:
            href = attributes.get("href") or ""
            url = parse_qs(urlsplit(href).query).get("uddg", [href])[0]
            self.results.append({"title": "", "url": url, "snippet": ""})
            self.field = "title"
        elif tag == "a" and "result__snippet" in classes and self.results:
            self.field = "snippet"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self.field = ""

    def handle_data(self, data: str) -> None:
        if self.field:
            self.results[-1][self.field] += data


def web_search(query: str) -> str:
    """Search the web with DuckDuckGo."""
    try:
        response = httpx.post(SEARCH_URL, data={"q": query}, headers={"User-Agent": "Mozilla/5.0"}, timeout=FETCH_TIMEOUT)
        response.raise_for_status()
    except httpx.HTTPError as error:
        return f"Error: the search failed: {error}"
    parser = SearchResults()
    parser.feed(response.text)
    results = [r for r in parser.results if "duckduckgo.com/y.js" not in r["url"]][:MAX_SEARCH_RESULTS]
    if not results:
        return f"No results for {query}."
    return "\n\n".join(
        f"{i}. {' '.join(r['title'].split())}\n   {r['url']}\n   {' '.join(r['snippet'].split())}"
        for i, r in enumerate(results, 1)
    )
