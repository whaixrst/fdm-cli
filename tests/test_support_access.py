from importlib.util import find_spec
from io import BytesIO
from unittest import TestCase, skipUnless

from fdm.validators.support import assess, recommend


def sample(open_side=False, arc=False):
    lines = ["G90", "M83", "G1 X0 Y0"]
    for i in range(1, 8):
        lines.extend([f"G1 Z{i * 0.2}", "; FEATURE: Outer wall", "G1 X0 Y0"])
        lines.extend(["G1 X8 E1", "G1 Y8 E1", "G1 X0 E1"])
        if not open_side:
            lines.append("G1 Y0 E1")
        if i in (1, 7):
            for j in range(41):
                lines.extend([f"G1 X0 Y{j * 0.2}", "G1 X8 E1"])
        elif i == 4:
            lines.extend(
                [
                    "; FEATURE: Support interface",
                    "G1 X3 Y4",
                    "G2 X5 I1 J0 E1" if arc else "G1 X5 E1",
                ]
            )
    return BytesIO(("\n".join(lines) + "\n").encode())


@skipUnless(
    all(find_spec(k) for k in ("numpy", "PIL", "scipy")), "needs assembly extras"
)
class SupportAccess(TestCase):
    def test_closed_and_open_exit(self):
        closed = assess(sample(), False, True, 0.4)
        self.assertEqual(closed["status"], "enclosed")
        self.assertEqual(closed["directions"], [])
        opened = assess(sample(True), False, True, 0.4)
        self.assertEqual(opened["status"], "straight_exit")
        self.assertEqual(opened["directions"], ["-X"])
        self.assertFalse(opened["physical_verified"])

    def test_unknown_is_not_clear(self):
        for stream, flag in [
            (sample(), None),
            (sample(), False),
            (sample(True, True), True),
            (BytesIO(b"G1 X1 Y1 Z1 E1\n"), True),
        ]:
            self.assertEqual(assess(stream, False, flag, 0.4)["status"], "unknown")

    def test_enclosed_respects_joint_and_assembly(self):
        for joint, locked, expected in [
            ("allowed", False, "split"),
            ("forbidden", False, "review"),
            ("allowed", True, "review"),
            (None, False, "review"),
        ]:
            screen = dict(
                locked=locked,
                preparation=dict(
                    action="one_piece", constraints=dict(joint=joint), reasons=[]
                ),
            )
            self.assertEqual(
                recommend(screen, [dict(support_access=dict(status="enclosed"))])[
                    "action"
                ],
                expected,
            )
            self.assertEqual(screen["preparation"]["action"], "one_piece")

    def test_support_only_levels_do_not_open_a_closed_wall(self):
        data = (
            sample()
            .getvalue()
            .replace(
                b"; FEATURE: Support interface",
                b"G1 Z0.89\n; FEATURE: Support interface",
            )
        )
        self.assertEqual(assess(BytesIO(data), False, True, 0.4)["status"], "enclosed")

    def test_clear_exit_only_resolves_overhang(self):
        from fdm.validators.support import priority

        def plates(status):
            return [dict(support_access=dict(status=status))]

        base = dict(action="review", constraints={}, reasons=[])
        for only, expected in [(False, "review"), (True, "one_piece")]:
            screen = dict(locked=False, preparation=dict(base, support_only=only))
            self.assertEqual(
                recommend(screen, plates("straight_exit"))["action"], expected
            )
            for status in ("restricted", "none", "unknown"):
                self.assertEqual(recommend(screen, plates(status))["action"], "review")
        self.assertLess(
            priority(dict(plates=plates("straight_exit"))),
            priority(dict(plates=plates("enclosed"))),
        )

    def test_over_budget_and_unlabelled_paths(self):
        from unittest.mock import patch

        with patch("fdm.validators.support.MAX_CELLS", 1):
            self.assertEqual(assess(sample(), False, True, 0.4)["status"], "unknown")
        plain = sample().getvalue().replace(b"Support interface", b"Inner wall")
        self.assertEqual(assess(BytesIO(plain), False, False, 0.4)["status"], "none")
        self.assertEqual(assess(BytesIO(plain), False, True, 0.4)["status"], "unknown")
