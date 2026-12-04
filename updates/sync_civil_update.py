"""Apply the supplied exact answer revision and stable-ID display index."""
from ast import literal_eval
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import sha256
from html import unescape
import csv
import io
import json
from pathlib import Path
import re
import sys
import unicodedata


HERE = Path(__file__).resolve().parent
PACKAGE = HERE / "civil_update_package.md"
SUBJECTS = {"刑法": "index", "民法": "civil", "法理学": "law", "宪法学": "constitution", "法制史": "history"}
BANK = re.compile(r'<script type="application/json" id="bank">(.*?)</script>', re.S)
COUNTS = dict(zip(SUBJECTS, (550, 949, 145, 126, 522)))
HASHES = {
    "INDEX_MAP_TSV": "1babf1733d66e484cbca838c4843f866ce09d4f0b106dc62f1e55e75975d7913",
    "PATCH_JSONL": "b984077a07bf0f58da0081b09b190717c3e739bbc15ae8f3761dc614f1999292",
    "CANONICAL_BANK": "36c71f20b0f9f2b30e1bcd9610864131c5d3bd1da47e5688af15e70d02e03c53",
}


def blocks(package):
    result = {}
    for name, digest in HASHES.items():
        raw = package.split("<!-- BEGIN_" + name + " -->\n", 1)[1].split("<!-- END_" + name + " -->", 1)[0]
        assert sha256(raw.encode()).hexdigest() == digest, name
        result[name] = raw
    return result


def canonical_rows(text):
    rows = []
    current = None
    subject, chapter = "", 0
    for line in text.splitlines():
        subject_match = re.fullmatch(r"(刑法|民法|法理学|宪法学|法制史)（(\d+)题）", line)
        chapter_match = re.fullmatch(r"第(\d+)章　.+（\d+题）", line)
        question = re.fullmatch(r"第(\d{4})题（(.+)）", line)
        if subject_match or chapter_match or question:
            if current:
                current["body"] = "\n".join(current.pop("lines")).strip()
                rows.append(current)
                current = None
        if subject_match:
            subject = subject_match[1]
            assert int(subject_match[2]) == COUNTS[subject]
        elif chapter_match:
            chapter = int(chapter_match[1])
        elif question:
            current = dict(subject=subject, chapter=chapter, no=int(question[1]), topic=question[2], lines=[])
        elif current:
            current["lines"].append(line)
    if current:
        current["body"] = "\n".join(current.pop("lines")).strip()
        rows.append(current)
    for row in rows:
        row["stem"] = row["body"].split("\nA．", 1)[0]
    assert Counter(row["subject"] for row in rows) == COUNTS
    return rows


def render(q, bank, recall):
    lines = [q["q"], *[letter + "．" + option for letter, option in zip("AB", q["options"])],
             "答案　" + "AB"[q["key"][0]], "记住　" + q["lead"]]
    lines += [letter + "项解析　" + value for letter, value in zip("AB", q["reasons"]) if value]
    for key, title in (("original", "完整题干"), ("note", "备注"), ("full", "完整解析")):
        if q.get(key) and q[key] not in (q["q"], q["lead"]):
            lines.append(title + "　" + q[key])
    if q.get("caseRefs"):
        rules = [unescape(re.sub(r"</?span[^<>]*>", "", bank["caseRules"][ref])) for ref in q["caseRefs"]]
        lines.extend(["案例规则", *dict.fromkeys(rules)])
    subject = bank.get("subject", {}).get("id", "criminal")
    if mnemonic := recall.get(subject + "/" + q["id"]):
        relation, word, join, *terms = mnemonic
        if bank.get("quickIndex", {}).get(q["id"], {}).get("recall") or all(term in q["lead"] for term in terms):
            lines.append(relation + "　" + join.join(terms) + "　口诀　" + word)
    return "\n".join(lines)


def length(value):
    meaningful = {"+", "-", "=", "%", "％", "→", "｜", "/", "×", "÷", "≤", "≥", "<", ">", "＋"}
    return sum(not c.isspace() and (not unicodedata.category(c).startswith("P") or c in meaningful) for c in value)


def revise(bank, subject, data, recall):
    before = deepcopy(bank)
    rows = [r for r in canonical_rows(data["CANONICAL_BANK"]) if r["subject"] == subject]
    mapping = [r for r in csv.DictReader(io.StringIO(data["INDEX_MAP_TSV"]), delimiter="\t") if r["subject"] == subject]
    patches = {(p["subject"], p["old_no"]): p for line in data["PATCH_JSONL"].splitlines() if line.strip()
               for p in [json.loads(line)]}
    assert len(rows) == len(mapping) == len(bank["quick"]) == COUNTS[subject]
    current = sorted(bank["quick"], key=lambda q: q["ch"])
    previous_index = bank.get("quickIndex", {})
    index, changed, skipped, length_notes = {}, 0, 0, []
    bank["quickIndex"] = index
    chapter_no = Counter()
    for no, (q, expected, ref) in enumerate(zip(current, rows, mapping), 1):
        chapter_no[q["ch"]] += 1
        joint = (subject, q["ch"], no, q["topic"], q["q"])
        target = (expected["subject"], expected["chapter"], expected["no"], expected["topic"], expected["stem"])
        assert joint == target, (q["id"], "联合定位键", joint, target)
        hashed = sha256(re.sub(r"\s+", "", unicodedata.normalize("NFKC", q["q"])).encode()).hexdigest()
        assert hashed == ref["stem_sha256"] and int(ref["old_no"]) == int(ref["new_no"]) == no, q["id"]
        assert int(ref["chapter"]) == q["ch"] and int(ref["chapter_no"]) == chapter_no[q["ch"]]
        assert ref["type"] == q["topic"]
        index[q["id"]] = dict(no=no, chapterNo=chapter_no[q["ch"]], globalNo=int(ref["global_no"]))
        mnemonic = recall.get(bank.get("subject", {}).get("id", "criminal") + "/" + q["id"])
        if mnemonic and (previous_index.get(q["id"], {}).get("recall") or all(term in q["lead"] for term in mnemonic[3:])):
            index[q["id"]]["recall"] = True
        p = patches.get((subject, no))
        assert bool(p) == (ref["changed"] == "1"), q["id"]
        if p:
            assert (p["subject"], p["chapter"], p["old_no"], p["type"], p["stem"]) == joint
            key = q["key"][0]
            assert "AB"[key] == p["key"]
            old = (p["old_correct"], p["old_memo"])
            new = (p["new_correct"], p["new_memo"])
            actual = (q["options"][key], q["lead"])
            if actual == old:
                q["options"][key], q["lead"] = new
                changed += 1
            else:
                assert actual == new, (q["id"], "第三种正文", actual, old, new)
                skipped += 1
            assert p["new_correct"] == p["new_memo"]
            actual_length = length(p["new_correct"])
            if actual_length != p["length"]:
                length_notes.append({"no": no, "declared": p["length"], "actual": actual_length})
        assert len(set(q["options"])) == 2
        assert render(q, bank, recall) == expected["body"], (q["id"], "完整目标正文不一致")
        if subject == "民法" and q["topic"] in ("法条", "案例"):
            assert length(q["options"][q["key"][0]]) <= 30, (no, q["id"], length(q["lead"]))
            comparable = lambda value: "".join(c for c in value if not c.isspace() and not unicodedata.category(c).startswith("P"))
            assert comparable(q["options"][q["key"][0]]) == comparable(q["lead"]), q["id"]
    assert len(index) == len(current)
    bank["quick"], bank["quickIndex"] = current, index
    original_by_id = {q["id"]: q for q in before["quick"]}
    assert before["questions"] == bank["questions"]
    for q in current:
        old = original_by_id[q["id"]]
        allowed = {"lead", "options"} if old != q else set()
        assert subject == "民法" or not allowed
        assert all(old.get(k) == q.get(k) for k in old.keys() | q.keys() if k not in allowed)
        if allowed:
            key = q["key"][0]
            assert old["options"][1-key] == q["options"][1-key]
    return {"updated": changed, "alreadyApplied": skipped, "count": len(current),
            "chapters": dict(chapter_no), "lengthNotes": length_notes}


def build(package=PACKAGE, source_dir=None):
    data = blocks(package.read_text(encoding="utf-8-sig"))
    all_mapping = list(csv.DictReader(io.StringIO(data["INDEX_MAP_TSV"]), delimiter="\t"))
    assert len(all_mapping) == 2292
    assert [int(row["global_no"]) for row in all_mapping] == list(range(1, 2293))
    report = {}
    source_root = source_dir or HERE / "publish-quick"
    output_root = source_dir or HERE / "site"
    if source_dir:
        template = BANK.sub(lambda m: '<script type="application/json" id="bank">__BANK__</script>',
                            (source_dir / "index.html").read_text(encoding="utf-8"), count=1)
    else:
        template = (HERE / "index.html").read_text(encoding="utf-8")
    pending = []
    for subject, name in SUBJECTS.items():
        filename = name + ".html"
        html = (source_root / filename).read_text(encoding="utf-8")
        bank = json.loads(BANK.search(html)[1])
        source = html.split("const recallPatterns={", 1)[1].split("function showRecall", 1)[0]
        recall = {key: literal_eval(value) for key, value in re.findall(r"^ *'([^']+)': (\[.*\]),$", source, re.M)}
        report[subject] = revise(bank, subject, data, recall)
        content = json.dumps(bank, ensure_ascii=False, separators=(",", ":")).replace("</", r"<\/")
        out = template.replace("__BANK__", content, 1)
        pending.append((output_root / filename, out.encode("utf-8")))
        # Idempotence is checked against the target data before publication.
        repeated = revise(deepcopy(bank), subject, data, recall)
        assert repeated["updated"] == 0
    for path, content in pending:
        path.write_bytes(content)
    return report


if __name__ == "__main__":
    print(json.dumps(build(Path(sys.argv[1]) if len(sys.argv) > 1 else PACKAGE,
                           Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else None), ensure_ascii=False))
