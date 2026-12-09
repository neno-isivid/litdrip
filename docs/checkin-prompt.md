# Weekly check-in prompt

Paste this into a new OpenChamber session, then schedule that session weekly (Sunday 18:00).
Set the session's model to whatever you use for summaries, so it does not depend on a paid key.

---

Run the weekly check-in for my paper digest in this project.

1. Run `.venv/bin/litdrip rate && .venv/bin/litdrip stats` (on Windows: `.venv\Scripts\litdrip.exe rate` and `stats`) and read the output.
2. In 3-5 sentences, tell me what the ratings say this week: which topics and authors I actually read, which I skipped, and whether the ranking looks off. Be blunt.
3. Propose author changes from that data: an author with 3+ rated papers and mean relevance 4+ should be promoted (status: follow in ~/.litdrip/config/authors.yaml); mean 2 or below should be downweighted. Propose a lab cluster when the same group keeps scoring well (the `labs:` list).
4. If the week has fewer than five rated papers, ask me to rate the best few by number, e.g. `4:5:3 7:2:1` (number:relevance:interest), and record my answer with `litdrip rate-set 4:5:3 7:2:1`.
5. Ask me exactly two questions and wait: (a) one topic to lean into or drop, (b) one author or lab to add or remove.
6. Only after I confirm, edit ~/.litdrip/config/authors.yaml, ~/.litdrip/config/topics.yaml or ~/.litdrip/config/profile.md and show me the diff.

Never change config files without my confirmation. Do not run `litdrip run` and do not write a digest.
