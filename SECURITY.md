# Security

## Reporting

Open a private security advisory at
<https://github.com/neno-isivid/litdrip/security/advisories/new>, or email the maintainer
if that is unavailable. Please do not open a public issue for a vulnerability. Expect a
reply within a week.

## Things worth knowing

**The Zotero button is off by default.** When you turn `zotero.button` on, litdrip writes
your Zotero API key into every HTML digest so the page can talk to the API directly. Any
file you share, sync to a public folder or commit then contains that key. Keep those
digests private, or rotate the key at <https://zotero.org/settings/keys> if one escapes.

**Digests are written to a folder you choose.** They contain the papers you read and the
notes you keep in them. Treat that folder as personal data, not as something to publish.

**API keys live in `~/.litdrip/config/settings.local.yaml`** (created with mode 0600) or
in environment variables. They are never sent anywhere except the service they belong to.

**Paper text goes to your model provider.** If you use a hosted model, the summary
request includes the paper text, the abstract, your `profile.md` and a little context
about recently read papers. Use a local model (Ollama, LM Studio) if that is not
acceptable. Before the first hosted call, setup asks you to confirm the disclosure; `litdrip
consent` shows it again. A paper that opens without a login is not automatically licensed for
third-party model use; check the article licence and your provider's terms.

## Scope

This tool fetches from public bibliographic APIs and writes local files. It has no
server, no accounts and no telemetry. Vulnerabilities in those upstream services are
out of scope.
