"""Check the agreed scope and handoff points in the development handbook."""

import re
import unittest

import generate_dev_index as index


def rows(page, heading):
    active = False
    for line in page.splitlines():
        if line.startswith("| " + heading + " |"):
            active = True
            continue
        if not line.startswith("|"):
            active = False
        elif active and not line.startswith("| ---"):
            yield [cell.strip() for cell in line.strip("|").split("|")]


class Milestones(unittest.TestCase):
    def setUp(self):
        dev = index.ROOT / "docs/dev"
        self.progress = (dev / "progress.md").read_text(encoding="utf-8")
        self.cases = (dev / "acceptance.md").read_text(encoding="utf-8")

    def check_record(self, cell):
        match = re.search(r"\bR[0-9]+\b", cell)
        self.assertIsNotNone(match, cell)
        self.assertIn("### " + match.group() + " ", self.cases)

    def test_scope_and_evidence(self):
        scope = {"H": 8, "M3.": 7, "W": 8, "M4.": 8, "F": 6, "A": 6}
        expected = [f"{key}{i}" for key, n in scope.items() for i in range(1, n + 1)]
        tasks = list(rows(self.progress, "编号"))
        self.assertCountEqual([row[0] for row in tasks], expected)
        for key, state, baseline, result in tasks:
            self.assertIn(state, "未开始 开发中 待集成 待验收 外部条件阻塞 已完成".split())
            self.assertTrue(baseline and result, key)
            if state == "已完成":
                self.check_record(result)

    def test_handoff_and_cases(self):
        for path in ("AGENTS.md", "docs/dev/index.md"):
            self.assertIn("progress.md)", (index.ROOT / path).read_text(encoding="utf-8"))
        steps = [row[0] for row in rows(self.progress, "步骤")]
        self.assertEqual(steps, [f"S{i}" for i in range(7)])
        cases = list(rows(self.cases, "案例"))
        for width in (4, 7):
            ids = [row[0] for row in cases if len(row) == width and all(row)]
            self.assertCountEqual(ids, [f"C{i}" for i in range(1, 7)])
        for case, *states in cases:
            if len(states) == 6:
                for state in states:
                    if state != "未验":
                        self.assertRegex(state, r"^(通过|失败|阻塞) R[0-9]+$", case)
                        self.check_record(state)
