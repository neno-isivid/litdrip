# Zotero (optional)

Zotero is the taste signal: papers you save into **00_want to read** count as interest,
papers under **01_read** count more, and the ranking shifts toward those topics. Only
those two trees are read — your own project folders are ignored. Each digest can also
carry a `+ Zotero` button that files a paper without leaving the page.

## What it does

- Reads saves from **00_want to read** and **01_read** and turns them into a per-topic
  multiplier (0.85–1.20, needs six delivered papers before a topic moves).
- Creates **00_want to read** with six subcollections (hydrology, AI/ML, LLMs,
  interpretability, adjacent fields, unsorted) and a parallel **01_read** tree you
  move finished papers into.
- Tags each item with `digest`, `want to read`, its primary topic, the journal
  abbreviation and the year.
- Checks the DOI before creating anything, so a second click or a second device does
  not make a duplicate.

Nothing outside those two folders is read, and the local table mirrors them: move an
item out and it stops counting at the next sync.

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
  button: false            # true embeds the key in the HTML — read below first
  upload_pdf: false
  watch_dir: "~/Downloads"
```

3. `litdrip zotero --check` creates the trees.
4. `litdrip interest` shows save rates per topic and the weights they produce.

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
