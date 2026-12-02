#!/usr/bin/env python3
"""Fetch external KeyAssort evidence into docs/audit/sources/.

Re-runnable and idempotent: existing outputs are skipped unless --force is
passed. Everything written stays under docs/audit/sources/.

Usage (from the repo root, UTF-8 mode is required on Windows):

    python -X utf8 tools/fetch_sources.py all
    python -X utf8 tools/fetch_sources.py website reviews
    python -X utf8 tools/fetch_sources.py video --force
    python -X utf8 tools/fetch_sources.py samples

Sources:
  website  keyassort.com marketing/manual pages
  reviews  third-party reviews and forum threads linked from the site
  video    YouTube transcripts for the fast-start videos
  samples  vendor xlsx/csv sample exports
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import io
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from bs4.dammit import UnicodeDammit

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "audit" / "sources"
MANIFEST = OUT / "manifest.json"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
HEADERS = [
    "-H",
    "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "-H",
    "Accept-Language: ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
]

WEBSITE_PAGES = [
    ("index", "https://keyassort.com/"),
    ("overview", "https://keyassort.com/overview.html"),
    ("manual", "https://keyassort.com/manual.html"),
    ("instructions", "https://keyassort.com/instructions.html"),
    ("fast-start", "https://keyassort.com/fast-start.html"),
    ("history", "https://keyassort.com/history.html"),
    ("page_faq", "https://keyassort.com/page_faq.html"),
    ("download", "https://keyassort.com/download.html"),
    ("reviews", "https://keyassort.com/reviews.html"),
    (
        "programma-proverki-poziciy-saita",
        "https://keyassort.com/programma-proverki-poziciy-saita.html",
    ),
]

REVIEWS = [
    ("devaka-info-keyassort", "https://devaka.info/articles/keyassort"),
    (
        "actualtraffic-otzyvy",
        "http://actualtraffic.ru/site/keyassort/otzyvy/",
    ),
    (
        "searchengines-14540752",
        "https://searchengines.guru/showpost.php?p=14540752&postcount=176",
    ),
    (
        "searchengines-14805224",
        "https://searchengines.guru/showpost.php?p=14805224&postcount=252",
    ),
    (
        "webmasters-thread-73475-p2",
        "http://webmasters.ru/forum/f26/keyassort-programma-dlya-klasterizacii-"
        "gruppirovki-poiskovyh-zaprosov-73475/index2.html",
    ),
    ("maultalk-topic195704", "http://www.maultalk.com/topic195704.html"),
    (
        "sbup-keyassort",
        "http://www.sbup.com/seo-forum/seo_servisy__seo_instrumenty_i_seo_utility/"
        "keyassort___programma_dlya_klasterizacii_gruppirovki_poiskovyh_zaprosov/",
    ),
    (
        "skladchik-113992",
        "https://skladchik.com/threads/"
        "%D0%9E%D0%BF%D1%82-keyassort-%D0%BF%D1%80%D0%BE%D0%B3%D1%80%D0%B0%D0%BC%D0%BC%D0%B0-"
        "%D0%B4%D0%BB%D1%8F-%D0%B3%D1%80%D1%83%D0%BF%D0%BF%D0%B8%D1%80%D0%BE%D0%B2%D0%BA%D0%B8-"
        "%D0%BF%D0%BE%D0%B8%D1%81%D0%BA%D0%BE%D0%B2%D1%8B%D1%85-%D0%B7%D0%B0%D0%BF%D1%80%D0%BE%D1%81%D0%BE%D0%B2-"
        "%D0%B4%D0%BB%D1%8F-seo-%D0%B8-%D0%BA%D0%BE%D0%BD%D1%82%D0%B5%D0%BA%D1%81%D1%82%D0%B0.113992/",
    ),
]

# The live forum dropped these old post IDs (redirect to /ru/forum/comment/... 404).
# Wayback snapshots from 2017 carry the original content.
REVIEW_FALLBACKS = {
    "https://searchengines.guru/showpost.php?p=14540752&postcount=176": (
        "http://web.archive.org/web/20170722070737/http://searchengines.guru:80/showpost.php?p=14540752&postcount=176",
        "live URL returns HTTP 404 (redirects to /ru/forum/comment/14540752); content from Wayback snapshot 2017-07-22",
    ),
    "https://searchengines.guru/showpost.php?p=14805224&postcount=252": (
        "http://web.archive.org/web/20170722070742/http://searchengines.guru:80/showpost.php?p=14805224&postcount=252",
        "live URL returns HTTP 404 (redirects to /ru/forum/comment/14805224); content from Wayback snapshot 2017-07-22",
    ),
    "http://www.maultalk.com/topic195704.html": (
        "http://web.archive.org/web/20181012150338/http://www.maultalk.com:80/topic195704.html",
        "live host times out / returns empty reply; content from Wayback snapshot 2018-10-12",
    ),
}

# Order and chapter titles come from fast-start.html (iframe order).
VIDEOS = [
    ("01", "dS8uCJESA9o", "Импорт"),
    ("02", "PTZBAPpp6vU", "Настройки программы"),
    ("03", "J9j0CptM-ic", "Кластеризация"),
    ("04", "trOK-jFXKl0", "Структурирование и экспорт"),
    ("05", "Z92JXIxe4kY", "Чистка семантического ядра"),
    ("06", "_ZVGEkUqu8Q", "Проверка позиций сайтов в поисковых системах"),
]

SAMPLES = [
    ("export.xlsx", "https://keyassort.com/files/export.xlsx"),
    ("2.xlsx", "https://keyassort.com/files/2.xlsx"),
    ("1.csv", "https://keyassort.com/files/1.csv"),
]


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec="seconds")


def log(msg: str) -> None:
    print(msg, flush=True)


def ensure_dirs() -> None:
    for sub in ("website", "reviews", "video", "samples"):
        (OUT / sub).mkdir(parents=True, exist_ok=True)


def load_manifest() -> list[dict]:
    if not MANIFEST.exists():
        return []
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def record(entry: dict) -> None:
    items = load_manifest()
    items = [i for i in items if i.get("local") != entry.get("local")]
    items.append(entry)
    items.sort(key=lambda i: (i.get("kind", ""), i.get("local", "")))
    MANIFEST.write_text(
        json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def curl_fetch(url: str, dest: Path, timeout: int = 45) -> tuple[int, str, int, str]:
    """Download url to dest. Returns (status, content_type, bytes, stderr)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    cmd = [
        "curl",
        "-sS",
        "-L",
        "--compressed",
        "--max-time",
        str(timeout),
        "--retry",
        "1",
        "--retry-delay",
        "1",
        "-A",
        UA,
        *HEADERS,
        "-o",
        str(tmp),
        "-w",
        "%{http_code}|%{content_type}|%{size_download}",
        url,
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
    except OSError as exc:
        return 0, "", 0, str(exc)
    meta = (proc.stdout or "").strip().splitlines()
    status, ctype, size = 0, "", 0
    if meta:
        parts = meta[-1].split("|")
        if len(parts) == 3:
            try:
                status = int(parts[0] or 0)
            except ValueError:
                status = 0
            ctype = parts[1]
            try:
                size = int(parts[2] or 0)
            except ValueError:
                size = 0
    if tmp.exists():
        tmp.replace(dest)
    return status, ctype, size, (proc.stderr or "").strip()


def decode_html(raw: bytes) -> str:
    dammit = UnicodeDammit(raw, is_html=True)
    if dammit.unicode_markup:
        return dammit.unicode_markup
    for enc in ("utf-8", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


NOISE_SELECTORS = [
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "nav",
    "header",
    "footer",
    "aside",
    ".is-sticky",
    ".copyright",
    ".navbar",
    ".navi",
    "#wm-ipp-base",
    "#wm-ipp-print",
    ".wb-autocomplete-suggestions",
    ".relatedThreads",
]


def clean_soup(soup: BeautifulSoup) -> None:
    for sel in NOISE_SELECTORS:
        for el in soup.select(sel):
            el.decompose()
    # XenForo/phpBB wrap the whole thread in a <form> for inline moderation;
    # only small search/login forms are disposable.
    for form in soup.find_all("form"):
        if len(form.get_text(" ", strip=True)) < 200:
            form.decompose()


def select_roots(soup: BeautifulSoup, url: str) -> list[Tag]:
    """Return content roots in document order.

    Forum threads need every post body, not just the largest one. For articles
    the first matching selector is authoritative; later selectors are fallbacks,
    not competitors (a site-wide `.content` wrapper is usually larger than the
    article itself).
    """
    host = urlparse(url).netloc.lower()
    if "searchengines.guru" in host or "webmasters.ru" in host:
        selectors = ["div[id^=post_message_]", "td[id^=td_post_]"]
    elif "maultalk.com" in host:
        selectors = [".post-content", ".entry-content", ".comment-content", "article"]
    elif "sbup.com" in host:
        selectors = ["div.post_wrapper", "div.postarea", "#forumposts", "article"]
    elif "skladchik.com" in host:
        selectors = ["div.messageContent", "article.message", ".message-body"]
    elif "devaka.info" in host:
        selectors = ["article", ".post-content", ".entry-content"]
    elif "actualtraffic.ru" in host:
        selectors = [".post", "article", ".entry-content", ".content"]
    else:
        selectors = ["main", "article", ".post", ".entry-content", ".content", "#content"]

    for sel in selectors:
        candidates = soup.select(sel)
        if not candidates:
            continue
        if "skladchik.com" in host:
            candidates = [
                el
                for el in candidates
                if not el.find_parent(class_="relatedThreads")
                and not el.find_parent(class_="messageBelowContainer")
            ]
        # Drop elements nested inside another candidate from the same selector.
        ids = {id(el) for el in candidates}
        top = [el for el in candidates if not any(id(p) in ids for p in el.parents)]
        if top and sum(len(el.get_text(" ", strip=True)) for el in top) > 200:
            return top

    if "keyassort.com" in host:
        purchase = soup.find("div", class_="purchase")
        if purchase:
            return [purchase]
        containers = soup.find_all("div", class_="container")
        if containers:
            return [max(containers, key=lambda el: len(el.get_text(" ", strip=True)))]

    return [soup.body or soup]


def norm_inline(text: str) -> str:
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text


def inline_md(el: Tag, base_url: str) -> str:
    out: list[str] = []
    for node in el.children:
        if isinstance(node, Comment):
            continue
        if isinstance(node, NavigableString):
            out.append(norm_inline(str(node)))
        elif isinstance(node, Tag):
            name = (node.name or "").lower()
            if name == "br":
                out.append("\n")
            elif name == "a":
                text = inline_md(node, base_url).strip()
                href = (node.get("href") or "").strip()
                if text and href and not href.startswith(("#", "javascript:", "mailto:")):
                    out.append(f"[{text}]({urljoin(base_url, href)})")
                else:
                    out.append(text)
            elif name in ("strong", "b"):
                inner = inline_md(node, base_url).strip()
                out.append(f"**{inner}**" if inner else "")
            elif name in ("em", "i"):
                inner = inline_md(node, base_url).strip()
                out.append(f"*{inner}*" if inner else "")
            elif name == "code":
                out.append(f"`{node.get_text(' ', strip=True)}`")
            elif name == "img":
                alt = (node.get("alt") or "").strip()
                if alt:
                    out.append(f"[{alt}]")
            else:
                out.append(inline_md(node, base_url))
    return "".join(out)


def table_md(table: Tag, base_url: str) -> list[str]:
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if not cells:
            continue
        row = []
        for cell in cells:
            text = inline_md(cell, base_url)
            text = re.sub(r"\s*\n\s*", "<br>", text).strip()
            text = text.replace("|", "\\|")
            row.append(text)
        rows.append(row)
    if not rows:
        return []
    width = max(len(r) for r in rows)
    if width == 1:
        out = []
        for r in rows:
            if r[0]:
                out.append(r[0])
                out.append("")
        return out
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    for r in rows[1:]:
        out.append("| " + " | ".join(r) + " |")
    return out


def list_md(el: Tag, base_url: str, ordered: bool, depth: int = 0) -> list[str]:
    out: list[str] = []
    idx = 1
    for li in el.find_all("li", recursive=False):
        marker = f"{idx}." if ordered else "-"
        text = inline_md(li, base_url).strip()
        text = re.sub(r"\s*\n\s*", " ", text)
        out.append("  " * depth + f"{marker} {text}".rstrip())
        for child in li.find_all(["ul", "ol"], recursive=False):
            out.extend(
                list_md(
                    child,
                    base_url,
                    ordered=(child.name or "").lower() == "ol",
                    depth=depth + 1,
                )
            )
        idx += 1
    return out


def walk_md(el: Tag, base_url: str, lines: list[str], depth: int = 0) -> None:
    for child in el.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            text = norm_inline(str(child)).strip()
            if text:
                lines.append(text)
                lines.append("")
            continue
        if not isinstance(child, Tag):
            continue
        name = (child.name or "").lower()
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(name[1])
            text = inline_md(child, base_url).strip()
            if text:
                lines.append("#" * level + " " + text)
                lines.append("")
        elif name == "p":
            text = inline_md(child, base_url).strip()
            if text:
                lines.append(text)
                lines.append("")
        elif name in ("ul", "ol"):
            items = list_md(child, base_url, ordered=name == "ol", depth=depth)
            if items:
                lines.extend(items)
                lines.append("")
        elif name == "table":
            lines.extend(table_md(child, base_url))
            lines.append("")
        elif name == "blockquote":
            text = inline_md(child, base_url).strip()
            if text:
                lines.extend("> " + ln for ln in text.splitlines() if ln.strip())
                lines.append("")
        elif name == "pre":
            text = child.get_text("\n", strip=False).strip("\n")
            if text:
                lines.extend(["```", text, "```", ""])
        elif name in ("div", "section", "article", "main", "span", "font", "center", "td"):
            walk_md(child, base_url, lines, depth)
        elif name in ("dl",):
            for dt_el in child.find_all("dt", recursive=False):
                term = inline_md(dt_el, base_url).strip()
                dd = dt_el.find_next_sibling("dd")
                desc = inline_md(dd, base_url).strip() if dd else ""
                if term:
                    lines.append(f"**{term}** {desc}".strip())
                    lines.append("")
        elif name in ("br", "hr"):
            lines.append("")
        else:
            text = inline_md(child, base_url).strip()
            if text:
                lines.append(text)
                lines.append("")


def html_to_md(html: str, url: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    clean_soup(soup)
    roots = select_roots(soup, url)
    chunks: list[str] = []
    for idx, root in enumerate(roots, start=1):
        lines: list[str] = []
        walk_md(root, url, lines)
        text = "\n".join(lines)
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = re.sub(r"[ \t]+\n", "\n", text).strip()
        if not text:
            continue
        if len(roots) > 1:
            chunks.append(f"## Post {idx}\n\n{text}")
        else:
            chunks.append(text)
    return title, "\n\n---\n\n".join(chunks) + "\n"


def write_md(
    path: Path,
    *,
    url: str,
    kind: str,
    status: int,
    content_type: str,
    title: str,
    body: str,
    note: str = "",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    front = [
        "---",
        f"source_url: {json.dumps(url, ensure_ascii=False)}",
        f"fetched_at: {json.dumps(now_iso())}",
        f"http_status: {status}",
        f"content_type: {json.dumps(content_type, ensure_ascii=False)}",
        f"kind: {kind}",
        f"title: {json.dumps(title, ensure_ascii=False)}",
    ]
    if note:
        front.append(f"note: {json.dumps(note, ensure_ascii=False)}")
    front.extend(["---", ""])
    header = [f"# {title or path.stem}", "", f"> Source: {url}", f"> Fetched: {now_iso()} (HTTP {status})", ""]
    path.write_text("\n".join(front + header) + body, encoding="utf-8")


def fetch_page(
    slug: str,
    url: str,
    kind: str,
    *,
    out_dir: Path,
    force: bool,
    timeout: int,
    save_raw: bool = False,
    fallback_url: str = "",
    fallback_note: str = "",
) -> dict:
    md_path = out_dir / f"{slug}.md"
    if md_path.exists() and not force:
        log(f"  skip {md_path.relative_to(ROOT)} (exists)")
        return {"url": url, "kind": kind, "local": str(md_path.relative_to(ROOT)), "status": "skipped"}
    tmp_html = out_dir / f".{slug}.html.tmp"
    status, ctype, size, err = curl_fetch(url, tmp_html, timeout=timeout)
    original_status = status
    note = ""
    if (status == 0 or status >= 400) and fallback_url:
        for attempt in range(5):
            fb_status, fb_ctype, fb_size, fb_err = curl_fetch(
                fallback_url, tmp_html, timeout=timeout
            )
            if fb_status == 200:
                status, ctype, _size, err = fb_status, fb_ctype, fb_size, fb_err
                note = fallback_note or f"original returned HTTP {original_status}; content from {fallback_url}"
                log(f"  fallback {original_status} -> {fb_status} {fallback_url}")
                break
            log(f"  fallback attempt {attempt + 1}: HTTP {fb_status} {fallback_url}")
            if attempt < 4:
                time.sleep(6)
    if status == 0 or not tmp_html.exists():
        write_md(
            md_path,
            url=url,
            kind=kind,
            status=status,
            content_type=ctype,
            title=f"Fetch failed: {url}",
            body=f"curl failed: {err}\n",
            note="network failure",
        )
        if tmp_html.exists():
            tmp_html.unlink()
        record({"url": url, "kind": kind, "local": str(md_path.relative_to(ROOT)), "status": status, "error": err, "fetched_at": now_iso()})
        log(f"  FAIL {status} {url} {err}")
        return {"url": url, "kind": kind, "local": str(md_path.relative_to(ROOT)), "status": status}

    raw = tmp_html.read_bytes()
    html = decode_html(raw)
    title, body = html_to_md(html, fallback_url if note and fallback_url else url)
    if status >= 400:
        note = f"HTTP {status}; body may be an error page"
        body = f"HTTP {status} {ctype} ({len(raw)} bytes)\n\n" + body[:20000]
    write_md(
        md_path,
        url=url,
        kind=kind,
        status=status,
        content_type=ctype,
        title=title,
        body=body,
        note=note,
    )
    if save_raw:
        raw_path = out_dir / f"{slug}.html"
        raw_path.write_bytes(raw)
    else:
        raw_path = None
    if tmp_html.exists():
        tmp_html.unlink()

    record(
        {
            "url": url,
            "kind": kind,
            "local": str(md_path.relative_to(ROOT)),
            "raw_html": str(raw_path.relative_to(ROOT)) if raw_path else "",
            "status": status,
            "content_type": ctype,
            "bytes": len(raw),
            "title": title,
            "fetched_at": now_iso(),
        }
    )
    log(f"  {status} {url} -> {md_path.relative_to(ROOT)} ({len(raw)} bytes)")
    return {"url": url, "kind": kind, "local": str(md_path.relative_to(ROOT)), "status": status}


def fetch_website(force: bool, timeout: int, save_raw: bool) -> None:
    log("Website pages:")
    out_dir = OUT / "website"
    for slug, url in WEBSITE_PAGES:
        fetch_page(
            slug,
            url,
            "website",
            out_dir=out_dir,
            force=force,
            timeout=timeout,
            save_raw=save_raw or slug == "fast-start",
        )


def fetch_reviews(force: bool, timeout: int) -> None:
    log("Reviews and forum threads:")
    out_dir = OUT / "reviews"
    for slug, url in REVIEWS:
        fallback_url, fallback_note = REVIEW_FALLBACKS.get(url, ("", ""))
        fetch_page(
            slug,
            url,
            "review",
            out_dir=out_dir,
            force=force,
            timeout=timeout,
            fallback_url=fallback_url,
            fallback_note=fallback_note,
        )


def fmt_ts(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


def transcript_text(video_id: str, timeout: int) -> tuple[str, str, list[tuple[float, str]]]:
    """Returns (language, error, snippets). Runs in a daemon thread."""
    box: dict = {}

    def work() -> None:
        try:
            from youtube_transcript_api import YouTubeTranscriptApi

            api = YouTubeTranscriptApi()
            fetched = None
            lang = ""
            last_error = ""
            for languages in (["ru"], ["en"]):
                try:
                    fetched = api.fetch(video_id, languages=languages)
                    lang = getattr(fetched, "language_code", languages[0])
                    break
                except Exception as exc:  # noqa: BLE001 - API raises many types
                    last_error = f"{type(exc).__name__}: {exc}"
            if fetched is None:
                box["error"] = last_error or "no transcript"
                return
            snippets = [(float(s.start), str(s.text)) for s in fetched]
            box["lang"] = lang
            box["snippets"] = snippets
        except Exception as exc:  # noqa: BLE001
            box["error"] = f"{type(exc).__name__}: {exc}"

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return "", f"timeout after {timeout}s", []
    return box.get("lang", ""), box.get("error", ""), box.get("snippets", [])


def parse_chapters() -> list[dict]:
    fast = OUT / "website" / "fast-start.html"
    if not fast.exists():
        return []
    soup = BeautifulSoup(fast.read_bytes(), "lxml")
    chapters: list[dict] = []
    for idx, frame in enumerate(soup.find_all("iframe"), start=1):
        src = frame.get("src") or ""
        match = re.search(r"(?:embed/|v=)([A-Za-z0-9_-]{11})", src)
        if not match:
            continue
        title = ""
        parent = frame.find_parent("div", class_="view")
        if parent:
            title = parent.get_text(" ", strip=True)
        chapters.append(
            {
                "order": idx,
                "video_id": match.group(1),
                "title": title,
                "embed_url": src,
            }
        )
    return chapters


def fetch_videos(force: bool, timeout: int) -> None:
    log("YouTube transcripts:")
    out_dir = OUT / "video"
    chapters = parse_chapters()
    if chapters:
        lines = ["# Fast-start video chapters", "", "Parsed from: https://keyassort.com/fast-start.html", f"Fetched: {now_iso()}", ""]
        lines.append("| # | Chapter title | YouTube ID | URL |")
        lines.append("|---|---|---|---|")
        for ch in chapters:
            lines.append(
                f"| {ch['order']} | {ch['title']} | `{ch['video_id']}` | https://www.youtube.com/watch?v={ch['video_id']} |"
            )
        lines.append("")
        (out_dir / "chapters.md").write_text("\n".join(lines), encoding="utf-8")
        log(f"  chapters.md ({len(chapters)} videos)")
    by_id = {ch["video_id"]: ch for ch in chapters}

    for order, video_id, fallback_title in VIDEOS:
        chapter = by_id.get(video_id, {})
        title = chapter.get("title") or fallback_title
        display_title = re.sub(r"^\d+\.\s*", "", title).strip() or fallback_title
        slug = re.sub(r"[^A-Za-z0-9_-]+", "-", fallback_title.lower()).strip("-")[:40]
        suffix = f"-{slug}" if slug else ""
        path = out_dir / f"{order}-{video_id}{suffix}.md"
        if path.exists() and not force:
            log(f"  skip {path.relative_to(ROOT)} (exists)")
            continue
        lang, error, snippets = transcript_text(video_id, timeout)
        url = f"https://www.youtube.com/watch?v={video_id}"
        header = [
            "---",
            f"source_url: {json.dumps(url)}",
            f"fetched_at: {json.dumps(now_iso())}",
            "kind: video",
            f"video_id: {video_id}",
            f"chapter: {json.dumps(title, ensure_ascii=False)}",
            f"language: {json.dumps(lang)}",
            "---",
            "",
            f"# {order}. {display_title} ({video_id})",
            "",
            f"> Video: {url}",
            f"> Embed: https://www.youtube.com/embed/{video_id}",
            "> Chapter source: https://keyassort.com/fast-start.html",
            f"> Fetched: {now_iso()}",
            f"> Transcript language: {lang or 'n/a'}",
            "",
        ]
        if error or not snippets:
            header.append(f"**No transcript available.** {error}")
            header.append("")
        else:
            header.append("## Transcript")
            header.append("")
            for start, text in snippets:
                clean = re.sub(r"\s+", " ", text).strip()
                if clean:
                    header.append(f"**[{fmt_ts(start)}]** {clean}")
                    header.append("")
        path.write_text("\n".join(header), encoding="utf-8")
        record(
            {
                "url": url,
                "kind": "video",
                "local": str(path.relative_to(ROOT)),
                "status": 200 if snippets else 0,
                "language": lang,
                "error": error,
                "segments": len(snippets),
                "fetched_at": now_iso(),
            }
        )
        state = f"{len(snippets)} segments {lang}" if snippets else f"NO TRANSCRIPT ({error})"
        log(f"  {video_id} {state} -> {path.relative_to(ROOT)}")


def inspect_xlsx(path: Path) -> dict:
    from openpyxl import load_workbook

    info: dict = {"file": path.name, "bytes": path.stat().st_size, "sheets": []}
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            header: list[str] = []
            samples: list[list[str]] = []
            row_count = 0
            max_cols = 0
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v) for v in row]
                if not any(v.strip() for v in vals):
                    continue
                row_count += 1
                max_cols = max(max_cols, len(vals))
                if not header:
                    header = vals
                elif len(samples) < 3:
                    samples.append(vals)
            info["sheets"].append(
                {
                    "name": ws.title,
                    "row_count": max(0, row_count - 1),
                    "total_rows": row_count,
                    "max_column": max_cols,
                    "header": header,
                    "sample_rows": samples,
                }
            )
    finally:
        wb.close()
    return info


def inspect_csv(path: Path) -> dict:
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe"):
        enc = "utf-16-le"
        text = raw[2:].decode("utf-16-le", errors="replace")
    elif raw.startswith(b"\xfe\xff"):
        enc = "utf-16-be"
        text = raw[2:].decode("utf-16-be", errors="replace")
    elif raw.startswith(b"\xef\xbb\xbf"):
        enc = "utf-8-sig"
        text = raw[3:].decode("utf-8", errors="replace")
    else:
        enc = "utf-8"
        text = raw.decode("utf-8", errors="replace")
    sample = text[:65536]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ";"
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    rows = [r for r in rows if any(c.strip() for c in r)]
    return {
        "file": path.name,
        "bytes": len(raw),
        "encoding": enc,
        "bom": raw[:4].hex(),
        "delimiter": delim,
        "row_count": max(0, len(rows) - 1),
        "header": rows[0] if rows else [],
        "sample_rows": rows[1:4],
        "column_count": max((len(r) for r in rows), default=0),
    }


def fetch_samples(force: bool) -> None:
    log("Vendor samples:")
    out_dir = OUT / "samples"
    inspection: list[dict] = []
    for name, url in SAMPLES:
        path = out_dir / name
        if path.exists() and not force:
            log(f"  skip {path.relative_to(ROOT)} (exists)")
        else:
            status, ctype, size, err = curl_fetch(url, path, timeout=60)
            log(f"  {status} {url} -> {path.name} ({size} bytes) {err}")
            record(
                {
                    "url": url,
                    "kind": "sample",
                    "local": str(path.relative_to(ROOT)),
                    "status": status,
                    "content_type": ctype,
                    "bytes": size,
                    "fetched_at": now_iso(),
                }
            )
        if not path.exists():
            inspection.append({"file": name, "error": "missing"})
            continue
        try:
            if path.suffix.lower() == ".xlsx":
                info = inspect_xlsx(path)
            elif path.suffix.lower() == ".csv":
                info = inspect_csv(path)
            else:
                info = {"file": name, "bytes": path.stat().st_size}
            info["source_url"] = url
            inspection.append(info)
            log(f"    inspected {name}")
        except Exception as exc:  # noqa: BLE001
            inspection.append({"file": name, "source_url": url, "error": f"{type(exc).__name__}: {exc}"})
            log(f"    inspect FAIL {name}: {exc}")
    (out_dir / "inspection.json").write_text(
        json.dumps(inspection, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "what",
        nargs="+",
        choices=["all", "website", "reviews", "video", "samples"],
        help="source group(s) to fetch",
    )
    parser.add_argument("--force", action="store_true", help="overwrite existing outputs")
    parser.add_argument("--timeout", type=int, default=45, help="per-request timeout seconds")
    parser.add_argument("--video-timeout", type=int, default=90, help="per-video transcript timeout")
    parser.add_argument("--raw", action="store_true", help="also keep raw HTML for every page")
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ensure_dirs()
    groups = set(args.what)
    if "all" in groups:
        groups = {"website", "reviews", "video", "samples"}
    if "website" in groups:
        fetch_website(args.force, args.timeout, args.raw)
    if "reviews" in groups:
        fetch_reviews(args.force, args.timeout)
    if "video" in groups:
        fetch_videos(args.force, args.video_timeout)
    if "samples" in groups:
        fetch_samples(args.force)
    log(f"Done. Manifest: {MANIFEST.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
