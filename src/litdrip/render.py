from __future__ import annotations

import html
import json
import re
from datetime import date

import bleach

from .summarize import _clean

ALLOWED_TAGS = ["p", "br", "hr", "strong", "em", "b", "i", "ul", "ol", "li", "a", "code", "pre",
                "blockquote", "h2", "h3", "div", "span"]
ALLOWED_ATTRS = {
    "a": ["href", "title"],
    "div": ["class", "data-paper"],
    "span": ["class"],
    "code": ["class"],
}
ALLOWED_PROTOCOLS = ["http", "https", "mailto"]

RATING_BLOCK = "Relevance  [ ]1  [ ]2  [ ]3  [ ]4  [ ]5     Interest  [ ]1  [ ]2  [ ]3  [ ]4  [ ]5"


def _fmt_date(value: str) -> str:
    try:
        return date.fromisoformat(value).strftime("%-d %b")
    except Exception:
        return value or ""


def _author_line(paper: dict) -> str:
    authors = paper.get("authors_list") or []
    if not authors:
        return ""
    if len(authors) <= 2:
        return ", ".join(authors)
    return f"{authors[0]}, {authors[1]} et al."


def _meta_line(paper: dict) -> str:
    bits = [f"`{paper.get('journal_short') or paper.get('journal') or 'preprint'}`"]
    if paper.get("published"):
        bits.append(_fmt_date(paper["published"]))
    authors = _author_line(paper)
    if authors:
        bits.append(authors)
    flags = []
    if paper.get("matched_author"):
        flags.append("👤 followed author")
    if paper.get("new_to_you"):
        flags.append("✨ new to you")
    if paper.get("tier") == "stretch":
        flags.append("💡 stretch")
    if paper.get("summary_source") == "fulltext":
        flags.append("📄 full text")
    elif paper.get("summary_source") == "abstract":
        flags.append("📝 abstract only")
    if flags:
        bits.append(" · ".join(flags))
    return " · ".join(bits)


def _links(paper: dict) -> str:
    links = []
    if paper.get("doi"):
        links.append(f"[DOI](https://doi.org/{paper['doi']})")
    elif paper.get("url"):
        links.append(f"[Link]({paper['url']})")
    if paper.get("pdf_url"):
        links.append(f"[PDF]({paper['pdf_url']})")
    if paper.get("url") and paper.get("doi"):
        links.append(f"[Landing page]({paper['url']})")
    return " · ".join(links)


def _deep_block(index: int, paper: dict, summary: str, extra_note: str = "") -> str:
    lines = [
        f"<!-- litdrip:{paper['id']} -->",
        f"## {index}. {paper['title']}",
        "",
        _meta_line(paper),
        "",
    ]
    if extra_note:
        lines += [f"> {extra_note}", ""]
    body = _clean(summary) if summary and summary.strip() else "_Summary unavailable — model returned nothing._"
    lines += [body, "", RATING_BLOCK, "", _links(paper), ""]
    return "\n".join(lines)


def render_markdown(day: date, deep: list[dict], headlines: list[dict], headline_lines: dict[str, str],
                    stretch: list[dict], summaries: dict[str, str], generated_at: str,
                    window_start: date, note: str = "") -> str:
    total = len(deep) + len(headlines) + len(stretch)
    head = [
        f"# What to read — {day.strftime('%a %-d %b %Y')}",
        "",
        f"`{len(deep)} deep · {len(stretch)} stretch · {len(headlines)} one-liners` · "
        f"window {window_start.strftime('%-d %b')}–{day.strftime('%-d %b')} · built {generated_at}",
        "",
        "Tick one number under Relevance and one under Interest — one tap per axis, on any device. "
        "The next run reads them and shifts what it shows you.",
        "",
    ]
    if note:
        head += [f"> {note}", ""]
    head.append("---")
    head.append("")
    body: list[str] = []

    index = 0
    for paper in deep:
        index += 1
        body.append(_deep_block(index, paper, summaries.get(paper["id"], "")))

    if stretch:
        body.append("---")
        body.append("")
        body.append("## 💡 Branch out")
        body.append("")
        for paper in stretch:
            index += 1
            note = "Off your usual beat on purpose — read it or skip it, both are informative."
            body.append(_deep_block(index, paper, summaries.get(paper["id"], ""), note))

    if headlines:
        body.append("---")
        body.append("")
        body.append("## Also out this window")
        body.append("")
        body.append("Ask for any of these to be written up properly: `expand 12, 17`.")
        body.append("")
        for paper in headlines:
            index += 1
            line = headline_lines.get(paper["id"]) or ""
            venue = paper.get("journal_short") or paper.get("journal") or ""
            pub = _fmt_date(paper.get("published", ""))
            link = f"https://doi.org/{paper['doi']}" if paper.get("doi") else (paper.get("url") or "")
            body.append(f"<!-- litdrip:{paper['id']} -->")
            bits = [f"{index}. **{paper['title']}**"]
            if line:
                bits.append(f" — {line}")
            authors = _author_line(paper)
            meta = " · ".join(x for x in (f"`{venue}`", pub, authors) if x)
            if link:
                meta += f" · [open]({link})"
            bits.append(f"  \n   {meta}")
            body.append("".join(bits))
            body.append("")

    footer = [
        "---",
        "",
        f"_{total} papers in this digest. Counts, sources and all your ratings live in `data/litdrip.db`._",
        "",
    ]
    return "\n".join(head + body + footer)


BASE_CSS = """
:root { color-scheme: light dark; }
* { box-sizing: border-box; }
body { margin:0 auto; padding:1.4rem 1.1rem 4rem; max-width:44rem;
  font:16px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
  color:#1c1c1e; background:#fbfbfa; }
@media (prefers-color-scheme: dark) { body { color:#e6e6e3; background:#151514; } a { color:#8ab4f8; } }
h1 { font-size:1.45rem; line-height:1.25; margin:0 0 .5rem; letter-spacing:-.01em; }
h2 { font-size:1.1rem; line-height:1.3; margin:2.2rem 0 .35rem; letter-spacing:-.01em; }
h2 + p { margin-top:0; }
p { margin:.55rem 0; }
ul { padding-left:1.1rem; margin:.4rem 0 .8rem; }
li { margin:.2rem 0; }
code { font-size:.85em; padding:.1rem .3rem; border-radius:4px; background:rgba(127,127,127,.14); }
a { color:#0b5cad; text-decoration:none; border-bottom:1px solid rgba(11,92,173,.35); }
hr { border:0; border-top:1px solid rgba(127,127,127,.25); margin:2rem 0; }
blockquote { margin:.8rem 0; padding:.3rem .9rem; border-left:3px solid rgba(127,127,127,.35); color:inherit; opacity:.85; }
strong { font-weight:650; }
.rating { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:.8rem; opacity:.75; white-space:pre-wrap; }
nav { font-size:.82rem; opacity:.7; margin-bottom:1.4rem; }
.sub { opacity:.65; font-size:.85rem; }
.hint { font-size:.72rem; opacity:.6; margin-left:.35rem; }
.zot { margin:.5rem 0 .1rem; }
.zotbtn { font:inherit; font-size:.78rem; line-height:1.2; padding:.3rem .65rem; border-radius:999px;
  border:1px solid rgba(127,127,127,.45); background:transparent; color:inherit; cursor:pointer; }
.zotbtn:hover { border-color:#0b5cad; color:#0b5cad; }
.zotbtn:disabled { opacity:.65; cursor:default; }
@media (prefers-color-scheme: dark) { .zotbtn:hover { border-color:#8ab4f8; color:#8ab4f8; } }
"""

ZOT_JS = """
<script id="litdrip-zot" type="application/json">{payload}</script>
<script>
(function () {{
  var cfg = JSON.parse(document.getElementById('litdrip-zot').textContent);
  var items = cfg.items || {{}};
  var mounts = document.querySelectorAll('.zot');
  if (!mounts.length) return;

  var api = 'https://api.zotero.org/users/' + cfg.library;
  var headers = {{ 'Zotero-API-Version': '3', 'Zotero-API-Key': cfg.key }};
  function label(id) {{ return 'litdrip:zot:' + (cfg.collection || 'root') + ':' + id; }}

  function alreadyThere(item) {{
    if (!item.DOI) return Promise.resolve(false);
    var url = api + '/items?q=' + encodeURIComponent(item.DOI) + '&limit=10';
    return fetch(url, {{ headers: headers }})
      .then(function (r) {{ return r.ok ? r.json() : []; }})
      .then(function (list) {{
        return (list || []).some(function (entry) {{
          return ((entry.data || {{}}).DOI || '').toLowerCase() === item.DOI.toLowerCase();
        }});
      }})
      .catch(function () {{ return false; }});
  }}

  function save(id, item, button) {{
    button.disabled = true;
    button.textContent = 'adding…';
    alreadyThere(item).then(function (exists) {{
      if (exists) return 'already';
      return fetch(api + '/items', {{
        method: 'POST',
        headers: Object.assign({{ 'Content-Type': 'application/json' }}, headers),
        body: JSON.stringify([item])
      }}).then(function (res) {{
        return res.json().catch(function () {{ return {{}}; }}).then(function (data) {{
          if (!res.ok) {{
            var msg = (data && data.message) || ('HTTP ' + res.status);
            if (res.status === 403) msg = 'the Zotero key has no write access to your library';
            throw new Error(msg);
          }}
          if (data.failed && Object.keys(data.failed).length) {{
            throw new Error(Object.values(data.failed)[0].message || 'rejected by Zotero');
          }}
          return 'added';
        }});
      }});
    }}).then(function (state) {{
      try {{ localStorage.setItem(label(id), '1'); }} catch (e) {{}}
      button.textContent = state === 'already' ? '✓ already in Zotero' : '✓ in Zotero';
    }}).catch(function (err) {{
      button.disabled = false;
      button.textContent = '+ Zotero';
      button.title = err.message;
      alert('Zotero said: ' + err.message);
    }});
  }}

  mounts.forEach(function (mount) {{
    var id = mount.dataset.paper;
    var item = items[id];
    if (!item) return;
    var button = document.createElement('button');
    button.className = 'zotbtn';
    button.type = 'button';
    var done = false;
    try {{ done = !!localStorage.getItem(label(id)); }} catch (e) {{}}
    button.textContent = done ? '✓ in Zotero' : '+ Zotero';
    button.disabled = done;
    button.addEventListener('click', function () {{ save(id, item, button); }});
    mount.appendChild(button);
  }});
}})();
</script>
"""

HTML_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<style>{css}</style>
</head>
<body>
{nav}
{body}
{zot_script}
</body></html>
"""


def _script_json(payload: dict) -> str:
    """JSON inside <script>: break any </script> the data might contain."""
    return json.dumps(payload).replace("</", "<\\/")


def render_html(md_text: str, title: str, nav: str = "", zotero: dict | None = None) -> str:

    import markdown as md

    text = md_text
    # ratings belong to the markdown; the page is read-only
    text = re.sub(r"(?m)^Relevance\s+\[ \]1.*$", "", text)
    text = text.replace(
        "Tick one number under Relevance and one under Interest — one tap per axis, on any device. "
        "The next run reads them and shifts what it shows you.",
        "Read-only view. Tick the boxes in the .md file; the next run reads them and shifts what it shows you.",
    )
    payload = None
    if zotero and zotero.get("items"):
        payload = zotero

        def mount(match):
            pid = match.group(1)
            if pid in payload["items"]:
                return f'<div class="zot" data-paper="{html.escape(pid)}"></div>'
            return ""

        text = re.sub(r"<!--\s*(?:wtrt|litdrip):(\S+?)\s*-->", mount, text)

    body = md.markdown(text, extensions=["extra", "sane_lists"])
    body = bleach.clean(body, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRS,
                        protocols=ALLOWED_PROTOCOLS, strip=True)
    script = ZOT_JS.format(payload=_script_json(payload)) if payload else ""
    return HTML_TEMPLATE.format(
        title=html.escape(title), css=BASE_CSS, body=body, nav=nav, zot_script=script
    )


INDEX_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>What to read</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ margin:0 auto; padding:1.4rem 1.1rem 4rem; max-width:40rem;
  font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; color:#1c1c1e; background:#fbfbfa; }}
@media (prefers-color-scheme: dark) {{ body {{ color:#e6e6e3; background:#151514; }} a {{ color:#8ab4f8; }} }}
h1 {{ font-size:1.4rem; margin:0 0 .2rem; letter-spacing:-.01em; }}
.sub {{ opacity:.65; font-size:.85rem; margin-bottom:1.6rem; }}
ul {{ list-style:none; padding:0; }}
li {{ display:flex; gap:.7rem; align-items:baseline; padding:.5rem 0; border-bottom:1px solid rgba(127,127,127,.2); }}
.day {{ font-variant-numeric:tabular-nums; font-size:.82rem; opacity:.6; min-width:6.2rem; }}
a {{ color:#0b5cad; text-decoration:none; }}
.counts {{ margin-left:auto; font-size:.75rem; opacity:.55; white-space:nowrap; }}
</style></head>
<body>
<h1>What to read</h1>
<div class="sub">{sub}</div>
<ul>{items}</ul>
</body></html>
"""


def render_index(entries: list[dict], sub: str) -> str:
    items = []
    for entry in entries:
        items.append(
            f'<li><span class="day">{entry["day"]}</span>'
            f'<a href="{entry["file"]}">{html.escape(entry["title"])}</a>'
            f'<span class="counts">{entry["counts"]}</span></li>'
        )
    return INDEX_TEMPLATE.format(sub=html.escape(sub), items="\n".join(items))
