# Contributing

Thanks for looking. Small, focused pull requests are easiest to review.

## Development

```bash
uv venv --python 3.12 .venv
uv pip install -e ".[dev]"
export LITDRIP_HOME="$PWD/.dev-home"   # keep your real digest out of development
.venv/bin/litdrip doctor
```

`LITDRIP_HOME` makes the tool read config, database and output from that directory
instead of `~/.litdrip`, so experiments never touch your actual reading history.

## What is most useful

- A bug report with the command, the traceback from `~/.litdrip/logs/`, and what you
  expected.
- A source you read that the digest misses, with its ISSN.
- A ranking case that went wrong: paste the title and what it should have scored.
- Documentation fixes, especially for people who have never used a terminal.

## Pull requests

- One concern per PR.
- `ruff check .` and `pytest` before pushing.
- No new dependency if the standard library will do.
- If you change behaviour, say what it does to an existing `~/.litdrip` install.

## Licence

By contributing you agree your work is released under the MIT licence.
