"""A Wikipedia-style Main Page for the left pane, built from the .zim file."""

import datetime as dt
import html
import random
import re
from posixpath import join as pjoin, normpath
from urllib.parse import quote, unquote, urlsplit

from bs4 import BeautifulSoup

from wikiai.zimwiki import norm_ws

_cache = {}

TOPICS = ["Art", "Biography", "Geography", "History", "Mathematics", "Science", "Society", "Technology",
          "Philosophy", "Religion", "Sport", "Music", "Literature", "Medicine", "Economics", "Language"]

MAIN_PAGE_TITLES = ["Main Page", "Main_Page", "Wikipedia:Main Page"]


def wiki_url(path):
    return "/wiki/" + quote(path, safe="/")


def _rewrite_links(frag, base_path):
    """Make relative links and images inside a fragment work from /home."""
    base_dir = base_path.rsplit("/", 1)[0] if "/" in base_path else ""

    def fix(url):
        if not url or url.startswith(("#", "data:", "mailto:")):
            return url
        parts = urlsplit(url)
        if parts.scheme or url.startswith("//"):
            return url  # external
        path = unquote(parts.path)
        joined = normpath(pjoin(base_dir, path)) if base_dir else normpath(path)
        while joined.startswith("../"):
            joined = joined[3:]
        joined = "" if joined == "." else joined.lstrip("/")
        return wiki_url(joined) + (f"#{parts.fragment}" if parts.fragment else "")

    for a in frag.find_all("a", href=True):
        a["href"] = fix(a["href"])
        a.attrs.pop("target", None)
    for img in frag.find_all("img"):
        for attr in ("src", "data-src"):
            if img.get(attr):
                img[attr] = fix(img[attr])
        if img.get("data-src") and not img.get("src"):
            img["src"] = img["data-src"]
        img.attrs.pop("srcset", None)
        img["loading"] = "lazy"
    for el in frag.find_all(["script", "style", "noscript"]):
        el.decompose()
    return frag


def _main_page(wiki):
    for t in MAIN_PAGE_TITLES:
        e, exact = wiki.find(t)
        if e is not None and exact:
            return e
    return None


def _snapshot_sections(wiki):
    """Featured article, Did you know, In the news, featured picture from the snapshot's Main Page."""
    e = _main_page(wiki)
    if e is None:
        return {}
    soup = BeautifulSoup(wiki.html_of(e), "lxml")
    out = {}
    for key in ("mp-tfa", "mp-dyk", "mp-itn", "mp-otd", "mp-tfp"):
        el = soup.find(id=key)
        if el is None:
            continue
        for junk in el.select("[class*=footer], .noprint, .mw-editsection"):
            junk.decompose()
        _rewrite_links(el, e.path)
        if norm_ws(el.get_text(" ")):
            out[key] = el.decode_contents()
    return out


def _date_article(wiki, day):
    title = f"{day:%B} {day.day}"
    e, exact = wiki.find(title)
    return e if (e is not None and exact) else None


def _on_this_day(wiki, day):
    """Events, births and deaths from the article for today's date (e.g. "November 10")."""
    e = _date_article(wiki, day)
    if e is None:
        return None
    soup = BeautifulSoup(wiki.html_of(e), "lxml")
    root = soup.select_one("#mw-content-text") or soup.body or soup
    for el in root.select("sup.reference, .mw-editsection, style, script"):
        el.decompose()
    buckets = {"events": [], "births": [], "deaths": []}
    current = None
    for el in root.find_all(["h2", "li"]):
        if el.name == "h2":
            name = norm_ws(el.get_text(" ")).lower()
            current = next((k for k in buckets if name.startswith(k)), None)
            continue
        if current is None or el.find(["ul", "ol"]):
            continue
        text = norm_ws(el.get_text(" "))
        if not re.match(r"^\d{1,4}( BC)?\s*[–\-]", text):
            continue
        _rewrite_links(el, e.path)
        buckets[current].append(el)
    if not buckets["events"]:
        return None
    rng = random.Random(day.toordinal())
    ev = buckets["events"]
    picks = sorted(rng.sample(range(len(ev)), min(5, len(ev))))
    items = "".join(f"<li>{ev[i].decode_contents()}</li>" for i in picks)

    def short(li):
        m = re.match(r"^(\d{1,4}(?: BC)?)\s*[–\-]\s*(.*)$", norm_ws(li.get_text(" ")))
        a = li.find("a", href=re.compile(r"^/wiki/(?!\d)"))
        if not m or a is None:
            return None
        name = a.get_text(" ").strip()
        return f'<a href="{html.escape(a["href"])}">{html.escape(name)}</a> (b. {m.group(1)})'

    def people(kind, label):
        lst = buckets[kind]
        chosen = [short(lst[i]) for i in sorted(rng.sample(range(len(lst)), min(3, len(lst))))] if lst else []
        chosen = [c.replace("(b. ", "(d. ") if kind == "deaths" else c for c in chosen if c]
        return f"{label}: " + ", ".join(chosen) if chosen else ""

    people_line = "; ".join(x for x in (people("births", "Births"), people("deaths", "Deaths")) if x)
    head = f'<p><b><a href="{wiki_url(e.path)}">{day:%B} {day.day}</a></b></p>'
    return head + f"<ul>{items}</ul>" + (f'<p class="otd-people">{people_line}</p>' if people_line else "")


def _first_image(soup, base_path):
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        w = img.get("width") or "0"
        try:
            w = int(re.sub(r"\D", "", str(w)) or 0)
        except ValueError:
            w = 0
        if src and (w == 0 or w >= 80) and not src.endswith(".svg") and "icon" not in src.lower():
            frag = BeautifulSoup(f'<img src="{html.escape(src)}">', "lxml").img
            _rewrite_links(frag.parent, base_path)
            return frag["src"]
    return None


def _random_articles(wiki, rng, n, min_lead=200, tries=400):
    seen, out = set(), []
    for _ in range(tries):
        if len(out) >= n:
            break
        try:
            e = wiki.resolve(wiki.zim.get_random_entry())
        except Exception:
            break
        if e.path in seen or e.title in MAIN_PAGE_TITLES:
            continue
        seen.add(e.path)
        try:
            if not e.get_item().mimetype.startswith("text/html"):
                continue
        except Exception:
            continue
        lead = wiki.lead(e, 1200)
        if len(lead) >= min_lead and not re.search(r"may refer to|is a list of", lead):
            out.append((e, lead))
    return out


def _article_of_the_day(wiki, rng):
    picks = _random_articles(wiki, rng, 1, min_lead=500)
    if not picks:
        picks = _random_articles(wiki, rng, 1, min_lead=150)
    if not picks:
        return None
    e, lead = picks[0]
    soup = BeautifulSoup(wiki.html_of(e), "lxml")
    img = _first_image(soup, e.path)
    lead = lead if len(lead) < 1100 else lead[:1100].rsplit(" ", 1)[0] + "..."
    text = html.escape(lead)
    title = html.escape(e.title)
    text = text.replace(title, f'<b><a href="{wiki_url(e.path)}">{title}</a></b>', 1) if title in text else text
    img_html = f'<a href="{wiki_url(e.path)}"><img class="lead-img" src="{html.escape(img)}" alt=""></a>' if img else ""
    return (f'{img_html}<p>{text} (<b><a href="{wiki_url(e.path)}">Full article...</a></b>)</p>'
            f'<div style="clear:both"></div>')


def _did_you_know(wiki, rng, n=5):
    """'... that X is ...?' lines from the first sentence of random articles that start with their own title."""
    items = []
    for e, lead in _random_articles(wiki, rng, 40, min_lead=120):
        if len(items) >= n:
            break
        first = re.split(r"(?<=[a-z0-9\)])\.\s", lead, maxsplit=1)[0].rstrip(".")
        first = re.sub(r"\s*\([^()]*\)", "", first)  # drop pronunciations and dates in brackets
        m = re.match(rf"^(the |a |an )?{re.escape(e.title)}\b(.*)$", first, re.I | re.S)
        if not m or len(first) > 220 or not m.group(2).strip():
            continue
        art = (m.group(1) or "").lower()
        link = f'<b><a href="{wiki_url(e.path)}">{html.escape(e.title)}</a></b>'
        items.append(f"<li>... that {html.escape(art)}{link}{html.escape(m.group(2))}?</li>")
    return f"<ul>{''.join(items)}</ul>" if items else None


def _explore(wiki, rng, n=6):
    rows = []
    for e, lead in _random_articles(wiki, rng, n, min_lead=80):
        snippet = lead if len(lead) < 140 else lead[:140].rsplit(" ", 1)[0] + "..."
        rows.append(f'<li><b><a href="{wiki_url(e.path)}">{html.escape(e.title)}</a></b>: {html.escape(snippet)}</li>')
    return f"<ul>{''.join(rows)}</ul>" if rows else None


def _topics(wiki):
    links = []
    for t in TOPICS:
        e, exact = wiki.find(t)
        if e is not None and exact:
            links.append(f'<a href="{wiki_url(e.path)}">{html.escape(t)}</a>')
    return " &middot; ".join(links)


def build_home(wiki, day=None):
    day = day or dt.date.today()
    key = (wiki.path, day.isoformat())
    if key in _cache:
        return _cache[key]
    rng = random.Random(day.toordinal())
    snap = _snapshot_sections(wiki)
    snap_date = html.escape(wiki.date)

    tfa = snap.get("mp-tfa")
    tfa_title = "From today's featured article" if tfa else "Today's article"
    if not tfa:
        tfa = _article_of_the_day(wiki, rng)
    dyk = snap.get("mp-dyk") or _did_you_know(wiki, rng)
    itn = snap.get("mp-itn")
    otd = _on_this_day(wiki, day) or snap.get("mp-otd")
    tfp = snap.get("mp-tfp")
    topics = _topics(wiki)

    def box(title, body, note=""):
        if not body:
            return ""
        note_html = f'<span class="note">{note}</span>' if note else ""
        return f'<h2>{html.escape(title)}{note_html}</h2><div class="mp-body">{body}</div>'

    left = box(tfa_title, tfa) + box("Did you know ...", dyk)
    right = (box("In the news", itn, f"as of {snap_date}") + box("On this day", otd)
             + ("" if itn else box("Browse by topic", f"<p>{topics}</p>" if topics else "")))
    if not itn and not otd:
        right += box("More to explore", _explore(wiki, rng))
    lower = box("Today's featured picture", tfp, f"from {snap_date}") if tfp else ""
    if itn and topics:
        lower += box("Browse by topic", f"<p>{topics}</p>")

    count = f"{wiki.zim.article_count:,}"
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Main Page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  body {{ margin: 0; padding: 18px 22px 40px; font: 14px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif;
         color: #202122; background: #fff; }}
  a {{ color: #3366cc; text-decoration: none; }} a:hover {{ text-decoration: underline; }}
  #banner {{ background: #f8f9fa; border: 1px solid #c8ccd1; padding: 16px 20px; text-align: center; margin-bottom: 14px; }}
  #banner .welcome {{ font: 28px/1.3 "Linux Libertine", Georgia, Times, serif; margin: 0; }}
  #banner .tag {{ margin: 4px 0 0; font-size: 14px; }}
  #banner .count {{ margin: 6px 0 0; font-size: 13px; color: #54595d; }}
  .cols {{ display: flex; gap: 14px; align-items: flex-start; }}
  .col {{ min-width: 0; border: 1px solid; padding: 0 0 6px; }}
  .left {{ flex: 55; background: #f5fffa; border-color: #cef2e0; }}
  .right {{ flex: 45; background: #f5faff; border-color: #cedff2; }}
  .lower {{ margin-top: 14px; background: #faf5ff; border: 1px solid #ddcef2; }}
  h2 {{ margin: 6px; padding: 3px 8px; font: bold 16px/1.4 "Linux Libertine", Georgia, Times, serif; border: 1px solid; }}
  .left h2 {{ background: #cef2e0; border-color: #a3bfb1; }}
  .right h2 {{ background: #cedff2; border-color: #a3b0bf; }}
  .lower h2 {{ background: #ddcef2; border-color: #afa3bf; }}
  h2 .note {{ font: normal 12px -apple-system, Arial, sans-serif; color: #54595d; margin-left: 8px; }}
  .mp-body {{ padding: 2px 12px 8px; overflow: hidden; }}
  .mp-body ul {{ padding-left: 20px; margin: 6px 0; }}
  .mp-body li {{ margin: 4px 0; }}
  .mp-body p {{ margin: 6px 0; }}
  .mp-body img {{ max-width: 100%; height: auto; }}
  #mp-tfa-img, #mp-dyk-img, #mp-itn-img, .lead-img {{ float: right; margin: 4px 0 6px 12px; max-width: 160px; }}
  .lead-img {{ max-height: 200px; width: auto; border: 1px solid #c8ccd1; }}
  .otd-people {{ font-size: 13px; }}
  .lower .mp-body {{ text-align: center; }}
  @media (max-width: 760px) {{ .cols {{ flex-direction: column; }} .col {{ width: 100%; }} }}
</style></head>
<body>
<div id="banner">
  <p class="welcome">Welcome to <a href="{wiki_url(_main_page(wiki).path) if _main_page(wiki) else '/home'}">Wikipedia</a>,</p>
  <p class="tag">the free encyclopedia that anyone can edit.</p>
  <p class="count">{count} articles in English &middot; offline snapshot from {snap_date}</p>
</div>
<div class="cols">
  <div class="col left">{left}</div>
  <div class="col right">{right}</div>
</div>
{f'<div class="lower">{lower}</div>' if lower else ''}
</body></html>"""
    _cache.clear() if len(_cache) > 8 else None
    _cache[key] = page
    return page
