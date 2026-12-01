"""HTML -> meaningful content. Keeps only the main content container so menu/footer edits
do not create false versions. Produces title, normalised text, per-heading blocks and hashes."""
import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urljoin

from bs4 import BeautifulSoup

DROP_TAGS = ["script", "style", "noscript", "svg", "iframe", "template", "form", "input", "button", "select"]
DEFAULT_MAIN = ["main", "article", "[role=main]", "#content", "#main"]
DEFAULT_STRIP = ["header", "footer", "nav", "aside", "[class*=cookie]", "[id*=cookie]"]
_WS = re.compile(r"[ \t ​]+")


def sha256(text: str | bytes) -> str:
    if isinstance(text, str):
        text = text.encode("utf-8")
    return hashlib.sha256(text).hexdigest()


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).replace("�", "'")
    return _WS.sub(" ", s).strip()


@dataclass
class Cleaned:
    title: str | None
    text: str
    blocks: list = field(default_factory=list)   # [(heading, text, hash)]
    pdf_links: list = field(default_factory=list)
    links: list = field(default_factory=list)
    main_found: bool = True

    @property
    def hash(self) -> str:
        return sha256(self.text)


def clean_html(html: str, base_url: str = "", main_selectors=None, strip_selectors=None) -> Cleaned:
    soup = BeautifulSoup(html, "lxml")
    title = None
    h1 = soup.find("h1")
    if h1 and norm_text(h1.get_text(" ")):
        title = norm_text(h1.get_text(" "))
    elif soup.title and soup.title.string:
        title = norm_text(soup.title.string)
    links = [urljoin(base_url, a["href"]) for a in soup.find_all("a", href=True)
             if not a["href"].startswith(("#", "mailto:", "tel:", "javascript:"))]
    main = None
    for sel in (main_selectors or DEFAULT_MAIN):
        main = soup.select_one(sel)
        if main and norm_text(main.get_text(" ")):
            break
        main = None
    found = main is not None
    root = main or soup.body or soup
    for t in root(DROP_TAGS):
        t.decompose()
    if not found:  # no main container: strip chrome instead
        for sel in (strip_selectors or DEFAULT_STRIP):
            for t in root.select(sel):
                t.decompose()
    page_links = [urljoin(base_url, a["href"]) for a in root.find_all("a", href=True)]
    heads = {norm_text(h.get_text(" ")) for h in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])}
    lines, last = [], None
    # the title is always part of the content identity: pages whose body is empty/JS-only must not collapse into duplicates
    for raw in ([title] if title else []) + root.get_text("\n").split("\n"):
        ln = norm_text(raw)
        if ln and ln != last:
            lines.append(ln)
        last = ln
    blocks, cur_h, cur = [], None, []
    for ln in lines:
        if ln in heads:
            if cur:
                blocks.append((cur_h, "\n".join(cur)))
            cur_h, cur = ln, []
        else:
            cur.append(ln)
    if cur or cur_h:
        blocks.append((cur_h, "\n".join(cur)))
    return Cleaned(
        title=title, text="\n".join(lines),
        blocks=[(h, t, sha256((h or "") + "\x1f" + t)) for h, t in blocks],
        pdf_links=sorted({l.split("#")[0] for l in page_links if l.lower().split("?")[0].endswith(".pdf")}),
        links=links, main_found=found,
    )


def diff_blocks(old_hashes: dict, new_blocks: list) -> dict:
    """old_hashes: {block_hash: (heading,text)}; new_blocks: [(h,t,hash)] -> what was added/removed."""
    new = {b[2]: (b[0], b[1]) for b in new_blocks}
    added = [new[h] for h in new if h not in old_hashes]
    removed = [old_hashes[h] for h in old_hashes if h not in new]
    clip = lambda items: [{"heading": h, "text": (t or "")[:300]} for h, t in items[:20]]
    return {"added_count": len(added), "removed_count": len(removed),
            "added": clip(added), "removed": clip(removed)}
