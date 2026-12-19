"""
International and India News RSS integration using Requests and BeautifulSoup4.
Fetches official RSS feeds, deduplicates articles, sorts newest-first,
and returns the top 2 headlines per category without ever fabricating news.
"""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import re
from typing import Any, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup
import requests

REQUEST_TIMEOUT = 10

INTERNATIONAL_FEEDS: List[Tuple[str, str]] = [
    ("BBC World News", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("NPR World News", "https://feeds.npr.org/1004/rss.xml"),
    ("The Guardian World", "https://www.theguardian.com/world/rss"),
]

INDIA_FEEDS: List[Tuple[str, str]] = [
    ("The Hindu", "https://www.thehindu.com/news/national/feeder/default.rss"),
    ("The Indian Express", "https://indianexpress.com/section/india/feed/"),
]


def _clean_summary(raw_html: str, max_len: int = 180) -> str:
    """Strip HTML tags from RSS summary/description and truncate cleanly."""
    if not raw_html:
        return "Summary unavailable."
    text = BeautifulSoup(raw_html, "html.parser").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 3].rstrip() + "..."
    return text or "Summary unavailable."


def _parse_pub_date(date_str: str) -> Optional[datetime]:
    """Parse RFC-2822 or ISO publication dates into timezone-aware UTC datetimes."""
    if not date_str:
        return None
    raw = date_str.strip()
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_rss_feed(source_name: str, url: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Fetch and parse a single RSS feed using BeautifulSoup4."""
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "WeatherMateAI/2.0 (+https://localhost)"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
    except requests.Timeout:
        return [], f"{source_name}: request timed out."
    except requests.RequestException as exc:
        return [], f"{source_name}: unavailable ({exc})."

    try:
        root = ET.fromstring(resp.content)
        items = root.findall(".//item")
    except ET.ParseError:
        soup = BeautifulSoup(resp.content, "html.parser")
        raw_items = soup.find_all("item")
        articles: List[Dict[str, Any]] = []
        for item in raw_items:
            title_tag = item.find("title")
            link_tag = item.find("link")
            desc_tag = item.find("description") or item.find("summary")
            pub_tag = item.find("pubdate") or item.find("published") or item.find("updated")
            title = title_tag.get_text(strip=True) if title_tag else ""
            link = link_tag.get_text(strip=True) if link_tag else ""
            if not title or not link:
                continue
            pub_raw = pub_tag.get_text(strip=True) if pub_tag else ""
            pub_dt = _parse_pub_date(pub_raw)
            articles.append(
                {
                    "title": title,
                    "summary": _clean_summary(desc_tag.get_text(" ", strip=True) if desc_tag else ""),
                    "source": source_name,
                    "published_at": pub_dt.strftime("%Y-%m-%d %H:%M UTC") if pub_dt else (pub_raw or "Date unavailable"),
                    "published_ts": pub_dt.timestamp() if pub_dt else 0.0,
                    "url": link,
                }
            )
        return articles, None

    articles = []
    for item in items:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = item.findtext("description") or item.findtext("summary") or ""
        pub_raw = (
            item.findtext("pubDate")
            or item.findtext("published")
            or item.findtext("updated")
            or ""
        ).strip()

        if not title or not link:
            continue

        pub_dt = _parse_pub_date(pub_raw)
        pub_display = (
            pub_dt.strftime("%Y-%m-%d %H:%M UTC") if pub_dt else (pub_raw or "Date unavailable")
        )

        articles.append(
            {
                "title": title,
                "summary": _clean_summary(desc),
                "source": source_name,
                "published_at": pub_display,
                "published_ts": pub_dt.timestamp() if pub_dt else 0.0,
                "url": link,
            }
        )

    return articles, None


def _collect_top_articles(
    feeds: List[Tuple[str, str]], limit: int = 2
) -> Dict[str, Any]:
    """Fetch feeds, deduplicate by title/URL, sort newest first, and return top N."""
    all_articles: List[Dict[str, Any]] = []
    errors: List[str] = []

    for source_name, url in feeds:
        items, err = _parse_rss_feed(source_name, url)
        if err:
            errors.append(err)
        all_articles.extend(items)

    # Sort newest first
    all_articles.sort(key=lambda a: a.get("published_ts", 0.0), reverse=True)

    # Deduplicate by normalized title and URL
    deduped: List[Dict[str, Any]] = []
    seen_titles = set()
    seen_urls = set()
    for art in all_articles:
        norm_title = re.sub(r"\W+", "", art["title"].lower())
        norm_url = art["url"].split("?")[0].rstrip("/").lower()
        if norm_title in seen_titles or norm_url in seen_urls:
            continue
        seen_titles.add(norm_title)
        seen_urls.add(norm_url)
        deduped.append(
            {
                "title": art["title"],
                "summary": art["summary"],
                "source": art["source"],
                "published_at": art["published_at"],
                "url": art["url"],
            }
        )
        if len(deduped) >= limit:
            break

    warning = None
    if len(deduped) == 0:
        warning = "Unable to retrieve headlines at this time."
    elif len(deduped) < limit:
        warning = f"Only {len(deduped)} valid article(s) available right now."

    return {
        "articles": deduped,
        "errors": errors,
        "warning": warning,
    }


def fetch_latest_news(limit_per_category: int = 2) -> Dict[str, Any]:
    """
    Fetch top 2 International and top 2 India news headlines.
    Records retrieval timestamp and never fabricates headlines.
    """
    retrieved_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    intl = _collect_top_articles(INTERNATIONAL_FEEDS, limit=limit_per_category)
    india = _collect_top_articles(INDIA_FEEDS, limit=limit_per_category)

    return {
        "international": intl["articles"],
        "india": india["articles"],
        "international_warning": intl["warning"],
        "india_warning": india["warning"],
        "errors": intl["errors"] + india["errors"],
        "retrieved_at": retrieved_at,
    }
