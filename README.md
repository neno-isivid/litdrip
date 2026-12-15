# litdrip

**A daily drip of new papers in your field.** It reads what was published in the last
five days, ranks it against what you actually read, writes a short gist and two
paragraphs per paper, and drops the result as a dated HTML page and markdown file in
a folder your phone already syncs.

No account, no dashboard, no feed to check. One file a day, with the links.

```mermaid
flowchart LR
  A[OpenAlex<br/>journals · authors · keyword search] --> D[dedupe<br/>DOI · arXiv ID · title]
  B[arXiv<br/>preprints] --> D
  C[journal RSS<br/>freshness] --> D
  D --> E[rank<br/>topics · venue · authors · recency<br/>what you saved]
  E --> F[full text<br/>when it opens without a login]
  F --> G[summarise<br/>gist · what they did · what is new]
  G --> H[YYYY-MM-DD.html<br/>YYYY-MM-DD.md]
  J[Zotero<br/>00_want to read · 01_read] --> E
```

## What a day looks like

```
# What to read — Tue 8 Dec 2026

## 1. National-scale autocalibration of a physically-based hydrological model

`HESS` · 7 Dec · J. Smith, A. Meyer et al. · ✨ new to you · 📄 full text

**Gist**
- Calibrates a distributed model at 3,400 gauges with a differentiable loss.
- Matches LSTM regionalisation while keeping interpretable parameters.
- Single country, no cross-domain transfer test.

**What they did**
200–300 words on data, method, baselines and the headline numbers, taken from
the paper itself rather than the abstract.

**What is actually new**
What this adds relative to prior work and what it does not establish. No advice,
no verdict on whether you should read it — that is your call.
```

Plus one deliberate branch-out pick a few days a week (something outside your usual
reading) and a list of one-line mentions for everything else that scored well.

## Quick start

Requires Python 3.12 and [uv](https://docs.astral.sh/uv/). Nothing else — no API key
is needed to try it.

```bash
git clone https://github.com/neno-isivid/litdrip.git
cd litdrip
uv venv --python 3.12 .venv
uv pip install -e .
.venv/bin/litdrip doctor
```

`doctor` creates `~/.litdrip/` with default configuration and checks the plumbing. Then:

```bash
.venv/bin/litdrip setup
```

It asks what you work on, resolves your journals to ISSNs, offers a model, and shows a
live preview of ten recent papers before it writes anything. Run it again later with
`litdrip setup --add` to add authors, journals or keywords: it reads the existing config
and appends only what is new, leaving everything else untouched. Say yes and you are done:

```bash
.venv/bin/litdrip run
```

Prefer editing files by hand? They are the five in `~/.litdrip/config/`:

| file | what it controls |
| --- | --- |
| `profile.md` | your field, what you know, what counts as novel |
| `topics.yaml` | keywords, search queries, topic weights |
| `journals.yaml` | journals, their ISSNs, weights |
| `authors.yaml` | people you follow (optional) |
| `settings.yaml` | window, counts, timezone, model, summary depth, schedule |

The digest lands in `~/.litdrip/out/`, and in your synced folder if you set one.
Prefer to let an agent do the setup? Point it at [AGENTS.md](AGENTS.md).

## Summary depth

`summary_depth` in `settings.yaml` (and asked in `setup`) sets how much prose you get:

| level | gist | prose | for |
| --- | --- | --- | --- |
| `short` | 2 bullets | ~100 words | skimming a broad field |
| `medium` | 3 bullets | ~250 words | the default |
| `deep` | 4 bullets | ~500 words | a paper you will argue with |

The structure stays the same — gist, what they did, what is actually new — only the
depth changes. Changing it applies to the next run; `litdrip resummarize` rewrites an
existing day at the new depth.

## Where papers come from

| source | what it contributes | notes |
| --- | --- | --- |
| [OpenAlex](https://openalex.org) | journals by ISSN, followed authors, keyword search across all publishers | free; an API key raises your daily budget |
| [arXiv](https://arxiv.org) | preprints in your topics and by your authors | no key, no cost |
| journal RSS | the newest items, a day or two before they reach OpenAlex | per-journal, optional |
| publisher full text | the actual methods and numbers, when the article opens without a login | natives for HESS/Copernicus, arXiv, PLOS, eLife |

A five-day window is deliberate: indexing lags publication, and a one-day window
silently misses papers. Duplicates are impossible to accumulate because records are
keyed by DOI, arXiv ID and normalised title, and anything already delivered is
skipped. Everything is local SQLite in `~/.litdrip/data/`.

## What gets installed

| component | what it is | needed |
| --- | --- | --- |
| Python 3.12 via [uv](https://docs.astral.sh/uv/) | runtime; uv installs litdrip in an isolated env, never your system Python | yes |
| litdrip | the tool, one SQLite file, one folder of digests | yes |
| [opencode](https://opencode.ai) | small CLI that gives litdrip access to models without you managing API keys | for summaries, or bring your own key |
| OpenAlex key | raises the free daily request budget | optional |
| Zotero key | reads your saves back as the taste signal, and can file papers into your library | optional |

The default model path is opencode: one call per paper, asking for prose and nothing
else. The free tiers need no key and no card. What that entails — free models are rate
limited and sometimes slow (the tool retries and falls back), paper text goes to the
model endpoint opencode routes to, and your database, your saves and your digests stay local.
Set `llm.provider: openai` with any OpenAI-compatible base URL — including a local
Ollama — to keep everything on your machine. `litdrip fetch` and `litdrip score` rank
papers with no model at all.

## How it decides

Ranking is a sum of simple parts, not a black box: keyword hits in the title (weighted
3×) and abstract, a small journal weight, a followed-author boost, recency, and a
multiplier learned from how often each topic earns a save in Zotero. Papers from tiny or
unknown venues are cut hard, which is what keeps predatory journals and repository
deposits out.

Novelty is TF-IDF distance to the nearest paper you have already been shown; it drives
the ✨ badge and the branch-out picks. There are no scores to click: a paper you save
into Zotero's want-to-read folder is the vote, and it is read back at the start of every
run, so the digest drifts towards what you actually open.

Nothing is a language-model guess except the three paragraphs of prose. Those are asked to
use only the paper's own text, and every number in them is checked against the paper text,
abstract and your context. A number that cannot be found gets one rewrite. If it still
cannot be found, the write-up carries a visible ⚠ line naming it, so you can check it.

## Daily or manual

It does **not** have to run on a schedule. `litdrip run` is a single command you can
use whenever you want a digest; `litdrip write --limit 3` makes a short one.

If you do want it automatic:

```bash
litdrip install-scheduler --hour 6 --minute 30
```

macOS writes a launchd job, Windows a Task Scheduler task, Linux prints the crontab
line. The job catches up when the machine wakes if it was asleep.

## Optional: Zotero

With a key set, Zotero is the taste signal: saves in **00_want to read** count as
interest, saves under **01_read** count more, and only those two trees are read. A topic
needs six delivered papers before its multiplier moves (0.85–1.20), so one good week
cannot take over. `litdrip interest` shows the per-topic save rates.

Zotero can also receive papers: `litdrip zotero 4,7` files them into broad
subcollections by number, and there is an optional `+ Zotero` button on each write-up —
but it writes your API key into the HTML, so it is off by default. Leave it off unless
the digest folder is private and stays that way. See [docs/zotero.md](docs/zotero.md).

## Cost and privacy

OpenAlex, arXiv and RSS are free. Summaries need a model: the default is a free
open-models tier through [opencode](https://opencode.ai), and you can point it at any
OpenAI-compatible endpoint instead, including a local Ollama, in which case nothing
leaves your machine. A ten-paper digest is a few tens of thousands of tokens.

Before the first summary goes to a hosted model, setup shows exactly what is sent and asks you
to confirm. `litdrip consent` shows the same disclosure later. We recommend that you set up
your own model: a local one (Ollama, LM Studio) or a provider you trust, set with
`llm.provider: openai` and its base URL. The free tier is convenient, not a recommendation.

What leaves your computer: the search queries sent to OpenAlex/arXiv/RSS, the paper text sent to whichever model you chose, and — for each summary — your `profile.md`
plus a short list of titles you recently read, so the prose can say what is new to *you*. Nothing else. No telemetry, no account, no analytics. Details and the full
list are in [docs/privacy.md](docs/privacy.md).

## Papers and their licences

litdrip takes a full text only when the article opens without a login or purchase, and it never
uses institutional or licensed access. Whether a copy may be sent to a third-party model
depends on the article's licence and your provider's terms, and that is your call. If it
matters to your institution, use a local model or set `fulltext: false` so only abstracts
are sent.

## Status

Early, but used daily. The guided setup, sources preview and optional Zotero
integration all work; a proper docs site is the next milestone. Issues and pull
requests welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

## Security

The optional Zotero button writes your API key into the generated HTML; keep those files
private and never commit them. Everything else that matters is in [SECURITY.md](SECURITY.md).

## Licence

MIT. See [LICENSE](LICENSE).
