# Privacy

litdrip runs on your machine. There is no account, no server, no telemetry and no
analytics.

## What stays local

- `~/.litdrip/data/litdrip.db` — every paper record, what was delivered, and the list of
  papers you saved in Zotero (titles, DOIs, folders).
- `~/.litdrip/config/` — your profile, topics, journals, authors, keys.
- The digest folder — dated HTML and markdown.

None of that is uploaded. If you point `sync_dir` at Nextcloud, iCloud or OneDrive, that
provider stores it like any other file.

## What leaves your machine

| destination | what is sent | when |
| --- | --- | --- |
| OpenAlex | keyword, ISSN and author queries | every fetch |
| arXiv | search queries | every fetch |
| journal RSS | a plain GET of the feed URL | every fetch |
| publisher sites | a GET of the PDF or article link, kept only if it opens without a login | for papers written up in depth |
| Zotero | a read of your collections and items, and only to your own library | at the start of a run, if configured |
| your model provider | paper text, abstract, **your `profile.md`**, and a short list of titles you recently read | per summary |

That last row is the one people miss. The model receives your research profile and a
little reading context so it can write "what is new to you" instead of a generic
abstract. If that is not acceptable, use a local model (Ollama, LM Studio) so nothing
leaves the machine, or shorten `profile.md`.

## Confirming a hosted model

Before the first summary goes to a hosted provider, `litdrip setup` shows the table above
for that provider and asks you to confirm. The confirmation is stored in
`settings.local.yaml`, bound to the provider and endpoint. If you change either, you are
asked again. Review or record it at any time with `litdrip consent`. A local endpoint
(`localhost`, `127.0.0.1`) needs no confirmation because nothing leaves the machine.

We recommend a local model or a provider you trust. The default free tier routes through
opencode, and litdrip does not choose the provider behind it.

## Keys

API keys live in `~/.litdrip/config/settings.local.yaml`, created with mode `0600`, or in
environment variables. They are only sent to the service they belong to.

The one exception is the optional Zotero button: switching it on writes your Zotero key
into every HTML digest so the page can call the API directly. Turn it on only for a
private folder, and rotate the key if a file escapes.

## Papers and their licences

litdrip keeps a full text only when the article opens without a login or purchase page, and
it never uses institutional or licensed access. Whether a copy may be sent to a third-party
model depends on the article's licence and your provider's terms. If that matters to you,
run a local model or set `fulltext: false` in `settings.yaml` so only abstracts are sent.
