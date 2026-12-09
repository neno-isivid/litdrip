# Zotero (optional)

Papers you rate 4 or higher can be pushed into Zotero, and each digest can carry a
`+ Zotero` button that files the paper without leaving the page.

## What it does

- Creates **00_want to read** with six subcollections (hydrology, AI/ML, LLMs,
  interpretability, adjacent fields, unsorted) and a parallel **01_read** tree you
  move finished papers into.
- Tags each item with `digest`, `want to read`, its primary topic, the journal
  abbreviation and the year.
- Checks the DOI before creating anything, so a second click or a second device does
  not make a duplicate.

## Setup

1. <https://zotero.org/settings/keys> → create a key with **library read/write**.
   The same page shows your numeric user ID.
2. Add to `~/.litdrip/config/settings.local.yaml`:

```yaml
zotero:
  library_id: "1234567"
  library_type: user
  api_key: "..."
  collection: "00_want to read"
  read_collection: "01_read"
  auto_add_min_relevance: 4
  button: false            # true embeds the key in the HTML — read below first
  upload_pdf: false
  watch_dir: "~/Downloads"
```

3. `litdrip zotero --check` creates the trees.
4. `litdrip zotero-tidy --apply` files anything already in the collection.

## The button and your API key

> **Do not share a digest that has the button on.** The key is written into every HTML
> file so the page can call the API without a server. Any file you email, sync to a
> public folder or commit then contains a working key for your library. The button is
> off by default; turn it on only for a private folder, and rotate the key at
> <https://zotero.org/settings/keys> if one escapes.

With `button: true`, the key is written into every HTML digest so the page can talk to
Zotero directly. That is fine for a private Nextcloud or iCloud folder and a bad idea
for anything public. Regenerating the key invalidates every existing copy. Leave it
off unless you accept that trade.
