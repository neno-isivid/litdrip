
from litdrip.ratings import parse_file

DIGEST = """# What to read

<!-- litdrip:doi:10.1/a -->
## 1. First paper

**Gist**
- one

Relevance  [ ]1  [ ]2  [ ]3  [x]4  [ ]5     Interest  [ ]1  [x]2  [ ]3  [ ]4  [ ]5

[DOI](https://doi.org/10.1/a)

<!-- litdrip:doi:10.1/b -->
## 2. Second paper

Relevance  [x]5  [ ]2  [ ]3  [ ]4  [ ]5     Interest  [ ]1  [ ]2  [ ]3  [ ]4  [ ]5

<!-- litdrip:doi:10.1/c -->
## 3. Untouched

Relevance  [ ]1  [ ]2  [ ]3  [ ]4  [ ]5     Interest  [ ]1  [ ]2  [ ]3  [ ]4  [ ]5
"""


def test_reads_ticked_boxes(tmp_path):
    path = tmp_path / "2026-01-01.md"
    path.write_text(DIGEST)
    rows = dict((pid, (rel, interest)) for pid, rel, interest in parse_file(path))
    assert rows["doi:10.1/a"] == (4, 2)
    assert rows["doi:10.1/b"] == (5, None)
    assert rows["doi:10.1/c"] == (None, None)


def test_highest_tick_wins(tmp_path):
    path = tmp_path / "d.md"
    path.write_text("<!-- litdrip:doi:1 -->\nRelevance  [x]1  [x]3  [ ]2  [ ]4  [ ]5     Interest  [ ]1  [ ]2  [ ]3  [ ]4  [ ]5\n")
    rows = parse_file(path)
    assert rows[0][1] == 3


def test_hand_typed_number(tmp_path):
    path = tmp_path / "d.md"
    path.write_text("<!-- litdrip:doi:2 -->\nRelevance 4     Interest 5\n")
    rows = parse_file(path)
    assert rows[0][1] == 4 and rows[0][2] == 5
