# Weekly check-in prompt

Paste this into a new OpenChamber session, then schedule that session weekly (Sunday 18:00).
This is entirely optional: the ranking learns from your Zotero saves on its own, at the
start of every daily run. The check-in is for the slower, editorial changes — author
promotions, lab clusters, topic weights — that need a person to agree.

Set the session's model to whatever you use for summaries, so it does not depend on a paid key.

---

Run the weekly check-in for my paper digest in this project.

1. Run `.venv/bin/litdrip interest && .venv/bin/litdrip stats` (on Windows:
   `.venv\Scripts\litdrip.exe`) and read the output. `interest` is the signal: my Zotero
   saves in `00_want to read` and `01_read` only, attributed to each paper's primary topic
   and to the authors I save most. Other collections are deliberately out of scope.
2. In 3-5 sentences, tell me what the data says this week: which topics earn saves, which I
   save rarely, which authors recur, and whether the digest's deep list matches that. Be blunt.
3. Propose author changes from the data: an author with 3+ saves in those two folders becomes
   `status: follow` in `~/.litdrip/config/authors.yaml`; an author whose digest papers are
   never saved is a downweight candidate. Propose a lab cluster for the `labs:` list when the
   same members keep co-authoring the papers I save; a lab needs `name` and `members`, and
   scores a paper when at least two members appear on it.
4. If the save table is empty (no Zotero key, or nothing saved this week), say so plainly.
   Do not invent interest, and do not ask me to rate papers: there is no rating system.
5. Ask me exactly two questions and wait: (a) one topic to lean into or drop, (b) one author or
   lab to add or remove.
6. Only after I confirm, edit `~/.litdrip/config/authors.yaml`, `~/.litdrip/config/topics.yaml`
   or `~/.litdrip/config/profile.md` and show me the diff.

Never change config files without my confirmation. Do not run `litdrip run` and do not write a digest.
