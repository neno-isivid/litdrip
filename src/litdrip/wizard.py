from __future__ import annotations

import shutil
import sys
from datetime import datetime
from pathlib import Path

import httpx
import yaml

from .util import CONFIG_DIR, ensure_home, log

OPENALEX = "https://api.openalex.org"

INTRO = """
litdrip setup
─────────────
A few questions, then a live preview of what it would fetch. Everything is editable
later in ~/.litdrip/config/; nothing is sent anywhere except the paper searches.
"""

PROFILE_TEMPLATE = """# Who you are, what you already know, and what "novel" means for you.
# This file goes into every summary prompt, so keep it honest and current.

## Background

{field}

## What I already know well

{known}

## What counts as new to me

Something is novel if it changes how a model, experiment or analysis is built, trained
or evaluated, or connects my field to a method I have not seen applied in it. Re-running
an existing approach on one more dataset is not novel. A new loss function, a new
diagnostic, a careful negative result, or a genuinely different way to learn structure
from data is.

## What I care about less

- Papers that only re-benchmark an existing method
- Purely descriptive work with no modelling component

## Reading style

I want the gist fast, then a paragraph of real substance: what they did, what the
numbers were, and what the limitation is.
"""


# ------------------------------------------------------------------ helpers


def _ask(prompt: str, default: str = "", required: bool = False) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        try:
            answer = input(f"{prompt}{suffix}: ").strip()
        except EOFError:
            if required and not default:
                print("\nNo input — stopping. Nothing was written.")
                raise SystemExit(1)
            return default
        if answer:
            return answer
        if default:
            return default
        if not required:
            return ""
        print("  (needed)")


def _ask_yes(prompt: str, default: bool = False) -> bool:
    suffix = " [Y/n]" if default else " [y/N]"
    answer = _ask(prompt + suffix)
    if not answer:
        return default
    return answer.lower().startswith("y")


def _ask_list(prompt: str) -> list[str]:
    raw = _ask(prompt)
    if not raw:
        return []
    return [part.strip() for part in raw.replace(";", ",").split(",") if part.strip()]


def _resolve_journal(client: httpx.Client, name: str) -> dict | None:
    try:
        resp = client.get(
            f"{OPENALEX}/sources",
            params={"search": name, "per-page": 5,
                    "select": "display_name,issn_l,issn,works_count,is_oa,is_in_doaj,is_core"},
            timeout=25,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
    except Exception as exc:
        log.warning("could not resolve %s: %s", name, exc)
        return None
    if not results:
        return None
    exact = [r for r in results if (r.get("display_name") or "").lower() == name.lower()]
    candidates = exact or [r for r in results if (r.get("works_count") or 0) > 500] or results
    best = max(candidates, key=lambda r: r.get("works_count") or 0)
    issns = [i for i in (best.get("issn") or []) if i]
    if best.get("issn_l") and best["issn_l"] not in issns:
        issns.insert(0, best["issn_l"])
    if not issns:
        return None
    short = best.get("display_name") or name
    if len(short) > 22:
        short = " ".join(short.split()[:3])
    return {
        "name": best.get("display_name") or name,
        "issn": issns,
        "short": short,
        "weight": 1.0,
        "oa": bool(best.get("is_oa")),
    }


def _resolve_author(client: httpx.Client, name: str) -> dict | None:
    try:
        resp = client.get(
            f"{OPENALEX}/authors",
            params={"search": name, "per-page": 5,
                    "select": "display_name,id,orcid,works_count,last_known_institutions"},
            timeout=25,
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
    except Exception as exc:
        log.warning("could not resolve %s: %s", name, exc)
        return None
    if not results:
        return None
    surname = name.split()[-1].lower()
    matches = [r for r in results if surname in (r.get("display_name") or "").lower()]
    pool = matches or results
    best = max(pool, key=lambda r: r.get("works_count") or 0)
    institutions = [i.get("display_name") for i in (best.get("last_known_institutions") or []) if i]
    print(f"    using {best.get('display_name')} — {best.get('works_count')} works"
          + (f", {institutions[0]}" if institutions else ""))
    return {
        "name": best.get("display_name") or name,
        "openalex_id": (best.get("id") or "").split("/")[-1],
        "orcid": (best.get("orcid") or "").replace("https://orcid.org/", ""),
        "arxiv": f"au:{surname.capitalize()}",
        "status": "follow",
        "lab": "",
        "note": "",
    }


def _is_customised() -> bool:
    """Fresh installs are seeded with defaults; that does not count as a config."""
    from .util import DEFAULTS

    if (CONFIG_DIR / "settings.local.yaml").exists():
        return True
    for path in CONFIG_DIR.glob("*"):
        default = DEFAULTS / path.name
        if path.is_file() and default.exists() and path.read_bytes() != default.read_bytes():
            return True
    return False


def _backup_config() -> Path | None:
    existing = [p for p in CONFIG_DIR.glob("*") if p.is_file() and p.name != "settings.local.yaml"]
    if not existing:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = CONFIG_DIR / f"backup-{stamp}"
    target.mkdir(parents=True, exist_ok=True)
    for path in existing:
        shutil.copy2(path, target / path.name)
    return target


def _write_yaml(path: Path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _read_yaml(path: Path, default: dict) -> dict:
    if not path.exists():
        return default
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else default


def extend_interests(new_keywords: list[str], new_journals: list[dict],
                     new_authors: list[dict]) -> dict:
    """Merge additions into the existing config without disturbing anything else."""
    topics_path = CONFIG_DIR / "topics.yaml"
    journals_path = CONFIG_DIR / "journals.yaml"
    authors_path = CONFIG_DIR / "authors.yaml"

    topics = _read_yaml(topics_path, {"topics": [], "stretch": []})
    topic_list = topics.get("topics") or []
    if not topic_list:
        topic_list = [{"id": "main", "label": "Main topic", "weight": 1.1,
                       "keywords": [], "openalex": [], "arxiv": []}]
        topics["topics"] = topic_list
    main = next((t for t in topic_list if t.get("id") == "main"), topic_list[0])
    keywords = list(main.get("keywords") or [])
    known = {k.lower() for k in keywords}
    added_keywords = []
    for kw in new_keywords:
        if kw and kw.lower() not in known:
            keywords.append(kw)
            known.add(kw.lower())
            added_keywords.append(kw)
    main["keywords"] = keywords
    searches = list(main.get("openalex") or [])
    known_search = {k.lower() for k in searches}
    for kw in added_keywords:
        if kw.lower() not in known_search:
            searches.append(kw)
            known_search.add(kw.lower())
    main["openalex"] = searches[:12]
    _write_yaml(topics_path, topics)

    journals = _read_yaml(journals_path, {"journals": []})
    existing = journals.get("journals") or []
    have_issn = {str(i) for j in existing for i in (j.get("issn") or [])}
    have_name = {(j.get("name") or "").lower() for j in existing}
    added_journals = []
    for journal in new_journals:
        if not journal:
            continue
        if journal["name"].lower() in have_name or set(map(str, journal["issn"])) & have_issn:
            continue
        existing.append(journal)
        have_issn.update(map(str, journal["issn"]))
        have_name.add(journal["name"].lower())
        added_journals.append(journal["name"])
    journals["journals"] = existing
    _write_yaml(journals_path, journals)

    authors = _read_yaml(authors_path, {"authors": [], "labs": []})
    existing_authors = authors.get("authors") or []
    have_ids = {a.get("openalex_id") for a in existing_authors}
    have_names = {(a.get("name") or "").lower() for a in existing_authors}
    added_authors = []
    for author in new_authors:
        if not author:
            continue
        if author.get("openalex_id") in have_ids or author["name"].lower() in have_names:
            continue
        existing_authors.append(author)
        have_ids.add(author.get("openalex_id"))
        have_names.add(author["name"].lower())
        added_authors.append(author["name"])
    authors["authors"] = existing_authors
    _write_yaml(authors_path, authors)

    return {"keywords": added_keywords, "journals": added_journals, "authors": added_authors}


# ------------------------------------------------------------------ setup


def run_setup(args) -> int:
    ensure_home()
    print(INTRO)
    answers = {}
    if args.answers:
        answers = yaml.safe_load(Path(args.answers).read_text(encoding="utf-8")) or {}
    interactive = not args.answers and sys.stdin.isatty()
    if not interactive and not args.answers:
        print("No terminal to ask questions in. Pass --answers answers.yaml, or run it "
              "from a normal terminal.")
        return 1

    config_path = CONFIG_DIR / "settings.yaml"
    current = yaml.safe_load(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}
    customised = _is_customised()
    if args.add:
        return _run_add(args, interactive)
    if customised and not args.force:
        if args.add:
            return _run_add(args, interactive)
        if interactive:
            print("\nA config already exists. What would you like to do?")
            print("  1) add authors, journals or keywords")
            print("  2) start over")
            print("  3) exit")
            choice = _ask("choose 1-3", default="1")
            if choice.startswith("3"):
                print("Nothing changed.")
                return 0
            if choice.startswith("1"):
                return _run_add(args, interactive)
        else:
            return _run_add(args, interactive)

    field = answers.get("field") or (_ask("What do you work on? One sentence", required=True) if interactive else "")
    keyword_text = answers.get("keywords") or (
        _ask("Keywords that should trigger a paper, comma separated", required=True) if interactive else "")
    keywords = [k.strip() for k in str(keyword_text).replace(";", ",").split(",") if k.strip()]
    if not keywords:
        print("No keywords given; nothing to search for.")
        return 1

    journal_names = answers.get("journals")
    author_names = answers.get("authors")

    with httpx.Client(timeout=30) as client:
        if journal_names is None and interactive:
            print("\nJournals you read. Names are enough; ISSNs are resolved for you.")
            journal_names = []
            while True:
                name = _ask("  journal name (blank to finish)")
                if not name:
                    break
                journal = _resolve_journal(client, name)
                if journal:
                    journal_names.append(journal["name"])
                    print(f"    ✓ {journal['name']} — {journal['issn'][0]}")
                else:
                    print("    ✗ could not resolve that one, skipped")

        journals = []
        for name in journal_names or []:
            if isinstance(name, dict):
                journals.append(name)
                continue
            journal = _resolve_journal(client, name)
            if journal:
                journals.append(journal)
                print(f"  journal: {journal['name']}")

        if author_names is None and interactive:
            print("\nAuthors to follow (optional — blank to skip).")
            author_names = []
            while True:
                name = _ask("  author name (blank to finish)")
                if not name:
                    break
                author = _resolve_author(client, name)
                if author:
                    author_names.append(author["name"])

        authors = []
        for name in author_names or []:
            if isinstance(name, dict):
                authors.append(name)
                continue
            author = _resolve_author(client, name)
            if author:
                authors.append(author)

    provider = answers.get("provider")
    if not provider and interactive:
        print("\nWhich model writes the summaries?")
        print("  1) free open-models tier via opencode (no key, rate limited)")
        print("  2) an OpenAI-compatible API (OpenAI, OpenRouter, Groq, LM Studio, Ollama)")
        print("  3) decide later — the digest will not run until you do")
        choice = _ask("choose 1-3", default="1")
        provider = {"1": "opencode", "2": "openai", "3": "none"}.get(choice[:1], "opencode")
    provider = provider or "opencode"

    model = answers.get("model")
    base_url = answers.get("base_url") or ""
    api_key = answers.get("api_key") or ""
    if not model:
        if provider == "openai":
            base_url = base_url or _ask("Base URL", default="https://api.openai.com/v1")
            model = _ask("Model name", default="gpt-4o-mini")
            api_key = api_key or _ask("API key (blank if the endpoint is local)")
        elif provider == "opencode":
            model = "opencode/deepseek-v4.1-flash-free"
        else:
            model = ""

    consent = None
    if provider in ("opencode", "openai"):
        from .llm import consent_entry, destination, disclosure

        dest = destination({"llm": {"provider": provider, "base_url": base_url, "api_key": api_key}})
        if not dest["local"]:
            print("\nBefore the first summary, here is what leaves this computer:")
            for line in disclosure(dest):
                print("  " + line)
            agreed = _ask_yes("\nSend summaries to this provider?", default=False) if interactive \
                else bool(answers.get("consent"))
            if agreed:
                consent = consent_entry(dest)
            else:
                provider, model = "none", ""
                print("No provider confirmed. The digest will not run until you confirm with "
                      "`litdrip consent`, or choose a local model.")

    depth = answers.get("summary_depth")
    if not depth and interactive:
        print("\nHow long should each write-up be?")
        print("  1) short  — two bullets, ~100 words, for skimming")
        print("  2) medium — three bullets, ~250 words (what most people want)")
        print("  3) deep   — four bullets, ~500 words, more numbers and baselines")
        choice = _ask("choose 1-3", default="2")
        depth = {"1": "short", "2": "medium", "3": "deep"}.get(choice[:1], "medium")
    from .summarize import resolve_depth

    depth = resolve_depth(depth)

    sync_default = str(Path.home() / "Documents" / "litdrip")
    sync_dir = answers.get("sync_dir")
    if sync_dir is None:
        sync_dir = _ask("\nWhere should the digests be written? A synced folder works well",
                        default=sync_default)
    sync_dir = str(Path(sync_dir).expanduser())
    Path(sync_dir).mkdir(parents=True, exist_ok=True)

    timezone = answers.get("timezone") or (_ask("Timezone", default="UTC") if interactive else "UTC")
    openalex_key = answers.get("openalex_api_key")
    if openalex_key is None and interactive:
        openalex_key = _ask("\nOpenAlex key (free, raises your daily budget — blank to skip)")

    backup = _backup_config() if customised else None
    if backup:
        print(f"\nold config copied to {backup}")

    label = field.split(",")[0].strip()
    if len(label) > 60:
        label = " ".join(label.split()[:8])
    topics = {
        "topics": [{
            "id": "main",
            "label": label or "Main topic",
            "weight": 1.1,
            "keywords": keywords,
            "openalex": keywords[:6],
            "arxiv": [],
        }],
        "stretch": [],
    }
    _write_yaml(CONFIG_DIR / "topics.yaml", topics)
    _write_yaml(CONFIG_DIR / "journals.yaml", {"journals": journals})
    _write_yaml(CONFIG_DIR / "authors.yaml", {"authors": authors, "labs": []})

    profile = PROFILE_TEMPLATE.format(field=field, known="\n".join(f"- {k}" for k in keywords[:5]))
    (CONFIG_DIR / "profile.md").write_text(profile, encoding="utf-8")

    settings_data = dict(current or {})
    defaults = yaml.safe_load((Path(__file__).parent / "defaults" / "settings.yaml").read_text())
    merged = {**defaults, **settings_data}
    merged.update({
        "timezone": timezone,
        "sync_dir": sync_dir,
        "summary_depth": depth,
        "model": model or merged.get("model", ""),
        "model_fallback": merged.get("model_fallback", ""),
    })
    _write_yaml(config_path, merged)

    local_path = CONFIG_DIR / "settings.local.yaml"
    local = yaml.safe_load(local_path.read_text(encoding="utf-8")) if local_path.exists() else {}
    local = dict(local or {})
    if provider == "openai":
        local["llm"] = {"provider": "openai", "base_url": base_url, "api_key": api_key}
    elif provider == "opencode":
        local["llm"] = {"provider": "opencode"}
    if consent:
        local["llm_consent"] = consent
    if openalex_key:
        local["openalex_api_key"] = openalex_key
    _write_yaml(local_path, local)
    try:
        import os

        os.chmod(local_path, 0o600)
    except OSError:
        pass

    print(f"\nwrote {CONFIG_DIR}")
    print(f"  {len(journals)} journals, {len(authors)} authors, {len(keywords)} keywords, "
          f"{depth} summaries")

    if provider != "none" and not args.skip_preview:
        if not _preview(interactive):
            print("\nNothing deleted — edit ~/.litdrip/config/topics.yaml and rerun "
                  "`litdrip setup`, or just run `litdrip write --limit 3` and see.")

    if interactive and _ask_yes("\nRun it automatically every morning at 06:30?", default=False):
        from .cli import cmd_install_scheduler

        class _Args:
            hour = 6
            minute = 30

        cmd_install_scheduler(_Args())

    cli = _cli_hint()
    print("\nDone. Try:")
    print(f"  {cli} write --limit 3    # a short digest right now")
    print(f"  {cli} run                # the full daily run")
    print(f"  html:     {Path(sync_dir)}")
    print(f"  markdown: {Path(sync_dir) / 'digests'}")
    return 0


def _cli_hint() -> str:
    """A bare `litdrip` only works when installed on PATH; a venv install needs the path."""
    import shutil
    import sys

    if shutil.which("litdrip"):
        return "litdrip"
    candidate = Path(sys.executable).parent / "litdrip"
    return str(candidate) if candidate.exists() else "litdrip"


def _preview(interactive: bool) -> bool:
    print("\nFetching the last few days to check the filters...")
    from . import db
    from .cli import score_candidates
    from .util import settings

    try:
        conn = db.connect()
        scored = score_candidates(conn, settings())
    except Exception as exc:
        print(f"  preview failed: {str(exc)[:160]}")
        return True
    if not scored:
        print("  nothing came back — keywords may be too narrow")
        return False
    print(f"\n  {len(scored)} candidates in the last 5 days. Best matches:\n")
    for paper in scored[:10]:
        venue = paper.get("journal_short") or paper.get("journal") or "preprint"
        print(f"   · {paper['title'][:84]}")
        print(f"     {venue} · {paper.get('published', '')}")
    if not interactive:
        return True
    return _ask_yes("\nDoes that look like your field?", default=True)


def _run_add(args, interactive: bool) -> int:
    answers = {}
    if args.answers:
        answers = yaml.safe_load(Path(args.answers).read_text(encoding="utf-8")) or {}
    if not interactive and not args.answers:
        print("No terminal to ask questions in. Pass --answers answers.yaml.")
        return 1

    print("\nAdding to the existing config. Press enter to skip any question.")
    keyword_text = answers.get("keywords")
    if keyword_text is None and interactive:
        keyword_text = _ask("New keywords, comma separated")
    new_keywords = [k.strip() for k in str(keyword_text or "").replace(";", ",").split(",") if k.strip()]

    journal_names = answers.get("journals")
    if journal_names is None and interactive:
        journal_names = []
        while True:
            name = _ask("New journal (blank to finish)")
            if not name:
                break
            journal_names.append(name)

    author_names = answers.get("authors")
    if author_names is None and interactive:
        author_names = []
        while True:
            name = _ask("Author to follow (blank to finish)")
            if not name:
                break
            author_names.append(name)

    new_journals = []
    new_authors = []
    with httpx.Client(timeout=30) as client:
        for name in journal_names or []:
            if isinstance(name, dict):
                new_journals.append(name)
                continue
            journal = _resolve_journal(client, name)
            if journal:
                new_journals.append(journal)
                print(f"  journal: {journal['name']}")
            else:
                print(f"  could not resolve {name}, skipped")
        for name in author_names or []:
            if isinstance(name, dict):
                new_authors.append(name)
                continue
            author = _resolve_author(client, name)
            if author:
                new_authors.append(author)

    added = extend_interests(new_keywords, new_journals, new_authors)
    if not any(added.values()):
        print("\nNothing new to add — the config already had all of that.")
        return 0
    print("\nadded:")
    for label, items in added.items():
        if items:
            print(f"  {label}: {', '.join(items)}")
    print("\nExisting entries were left alone. `litdrip run` uses them next time.")
    return 0
