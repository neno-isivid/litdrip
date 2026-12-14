# Setup instructions (for an AI coding agent)

You are setting up a personal paper digest. It scans new literature in configured
domains, summarises it with an LLM, and writes one HTML + one markdown file per day
into a synced folder, plus a ranking that adapts to what the user saves in Zotero.

Follow the steps in order. Do not copy the original author's research profile or
topic list — the user must supply their own. Ask before inventing research areas.

## 0. What you need

- `git`
- Python 3.12 through `uv` (<https://docs.astral.sh/uv/>)
- One way to reach an LLM, either:
  - **opencode** installed and authenticated (`opencode --version`), or
  - an **OpenAI-compatible API**: base URL + key (OpenAI, OpenRouter, Groq, LM Studio,
    Ollama at `http://localhost:11434/v1`, vLLM, ...).

## 1. Install

```bash
git clone <this repo> reading && cd reading
uv venv --python 3.12 .venv
uv pip install -e .
.venv/bin/litdrip doctor
```

Windows: `.venv\Scripts\litdrip.exe doctor`, and Python is `.venv\Scripts\python.exe`.

`doctor` should report the database, a reachable OpenAlex, a writable output folder
and the config counts. It may warn about the OpenAlex key — that is expected for now.

## 2. Ask the user for their setup

Collect, in one message:

1. Their domain: field, subfields, methods they care about, what they already know
   well, what they consider novel, what they want less of.
2. Journals they read (names are enough; you resolve ISSNs).
3. Authors they follow (names and institutions, so IDs can be disambiguated).
4. Where the digest should sync (Nextcloud / OneDrive / Dropbox path), or none.
5. Their timezone.
6. Which LLM path from step 0 they want.

## 3. Configure

Fastest path, and what you should use unless the user wants to tune details:

```bash
.venv/bin/litdrip setup --answers answers.yaml --force --skip-preview
```

Later additions use the same answers file with `--add`, which appends instead of replacing.

`answers.yaml` takes: `field`, `keywords` (comma string or list), `journals` (names),
`authors` (names), `provider` (`opencode` or `openai`), `model`, `base_url`, `api_key`,
`timezone`, `sync_dir`, `openalex_api_key`, `summary_depth` (`short`, `medium`, `deep`).

Everything below is what the wizard writes, if you need to change it afterwards.

Rewrite these files; they ship with the author's own choices.

| file | contents |
| --- | --- |
| `~/.litdrip/config/profile.md` | their background, known methods, what counts as novel, what to deprioritise |
| `~/.litdrip/config/topics.yaml` | their topics: `id`, `label`, `weight`, `keywords`, `openalex` queries, `arxiv` queries |
| `~/.litdrip/config/journals.yaml` | their journals: `name`, `issn` (list), `short`, `weight`, `oa`, optional `rss` |
| `~/.litdrip/config/authors.yaml` | followed authors: `name`, `openalex_id`, `orcid`, `arxiv` surname query, `status` |
| `~/.litdrip/config/settings.yaml` | `timezone`, `sync_dir`, `model`, counts, thresholds |

Resolve journal ISSNs:

```bash
curl -s "https://api.openalex.org/sources?search=JOURNAL%20NAME&per-page=3&select=display_name,issn_l,issn" | jq '.results'
```

Resolve author IDs (pick the record whose ORCID and institution match, never the
first hit blindly):

```bash
curl -s "https://api.openalex.org/authors?search=First%20Last&per-page=5&select=display_name,id,orcid,works_count,last_known_institutions" | jq '.results'
```

Set `arxiv: "au:Surname"` (surname only; `au:Surname_Initial` returns nothing) and
`status: follow` for people whose work should always get a full write-up.

## 4. Secrets and local paths

Create `~/.litdrip/config/settings.local.yaml` (gitignored, overrides `settings.yaml`):

```yaml
openalex_api_key: "..."        # https://openalex.org/settings/api, free
sync_dir: "/absolute/path/to/synced/Reading"
llm:
  provider: opencode           # or openai
  # base_url: "https://api.openai.com/v1"
  # api_key: "sk-..."
```

With the `openai` provider, set `model:` in `settings.yaml` to a model the endpoint
serves (e.g. `gpt-4o-mini`, `llama3.1:8b`). With `opencode`, keep an
`opencode/<model>` id; the `-free` tiers need no key.

Never commit `settings.local.yaml`.

## 5. First run, before scheduling

```bash
.venv/bin/litdrip doctor --llm          # must print the model replying PONG
.venv/bin/litdrip write --limit 2       # short digest, ~2 minutes
```

Read the produced file with the user. Fix the profile or keywords if the papers are
off-topic. Then a full run:

```bash
.venv/bin/litdrip run
```

Acceptance: `out/digests/<today>.md` exists, `out/<today>.html` exists, and every
deep write-up has Gist / What they did / What is actually new.

## 6. Schedule it

```bash
.venv/bin/litdrip install-scheduler --hour 6 --minute 30
```

macOS writes a launchd job, Windows a Task Scheduler task, Linux prints the crontab
line. On macOS the job runs when the machine wakes if it was asleep.

## 7. Optional: weekly check-in

Optional. The ranking learns from Zotero saves on its own, at the start of every run,
so nothing here is required. If the host has OpenChamber (or any agent scheduler), open a
persistent session and paste `docs/checkin-prompt.md`, then schedule it weekly. It reads
`litdrip interest`, proposes author and topic changes, and asks before editing config.

## 8. Optional: Zotero

Only if the user asks. Needs a Zotero API key with **library write** access and their
numeric user ID from <https://zotero.org/settings/keys>. Add the `zotero:` block to
`settings.local.yaml` (template in `settings.yaml`), then:

```bash
.venv/bin/litdrip zotero --check     # creates the collection tree
.venv/bin/litdrip interest           # saves -> topic weights, read back from Zotero
```

Only `00_want to read` and `01_read` are read; other collections are ignored, so never
suggest pointing it at someone's whole library. A save is positive evidence only —
leaving a paper alone is not a dislike. The HTML buttons embed the API key, so the digest
folder must stay private.

## Pitfalls

- A five-day fetch window is intentional: indexing lags publication. Dedupe is by DOI,
  arXiv ID and normalised title, so overlap never duplicates.
- `min_deep_score` / `min_headline_score` gate quality. If a digest looks thin, lower
  them slightly rather than removing them; junk from broad OpenAlex searches is real.
- Cloud folders on macOS sometimes throw `EDEADLK` / "Need authenticator". Publishing
  retries and renames atomically; if a run still fails to sync, `litdrip render` re-copies.
- Never delete `~/.litdrip/data/litdrip.db` casually: it holds delivery history and the
  Zotero save mirror, not just a cache.
- On Windows the summariser hands long prompts over as a file because command lines
  cap at 32k characters.
