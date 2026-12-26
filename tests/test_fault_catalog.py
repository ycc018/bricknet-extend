import unittest
from decision.catalog import RULES, OPERATORS, diagnostics, contact_category


class CatalogTests(unittest.TestCase):
    def test_color_aliases_for_custom_text(self):
        from requirements_parser import preferences

        self.assertEqual(preferences("定制车", color="蓝色")["body_color"]["value"], "blue")
        self.assertEqual(
            preferences("车", color="dark bluish grey")["body_color"]["value"], "dark bluish grey"
        )

    def test_ranking_uses_visual_score_only_after_required_and_preferences(self):
        from decision.policy import select

        base = dict(
            scope="v0.1",
            outcome="ELIGIBLE",
            awaiting=False,
            failed=[],
            pending=[],
            preferences={"appearance": "PASS"},
        )
        rows = [
            dict(base, candidate_id="C01", appearance_score=0.57),
            dict(base, candidate_id="C02", appearance_score=0.94),
            dict(base, candidate_id="C03", appearance_score=1, failed=["rotation"]),
        ]
        self.assertEqual(select(rows, 1)[0]["candidate_id"], "C02")

    def test_rendered_report_records_edits(self):
        from pipeline.summary import _edits

        lines = []
        _edits(
            lines,
            {
                "edits": [
                    dict(
                        candidate_id="C01",
                        parent_version=1,
                        version=2,
                        action="REFIT_AXLES",
                        source_request="case-R0001",
                    )
                ]
            },
        )
        self.assertIn("双通轴", "".join(lines))
        self.assertIn("v1", "".join(lines))
        self.assertIn("v2", "".join(lines))

    def test_taxonomy_and_action_registry(self):
        self.assertEqual(len(RULES), 30)
        self.assertEqual(len(OPERATORS), 10)
        self.assertEqual({a for r in RULES.values() for a in r.actions}, set(OPERATORS))
        self.assertTrue(all(r.title and r.advice for r in RULES.values()))
        self.assertNotIn("REFIT_AXLES", OPERATORS)
        self.assertNotIn("PAINT_BODY", OPERATORS)

    def test_gravity_subtypes_preserve_full_vehicle_and_wheel_failures(self):
        report = {
            "results": [
                dict(
                    check="straight_roll",
                    status="FAIL",
                    code="ROLL_CHASSIS_CONTACT",
                    evidence=[dict(code="WHEEL_SLIP", status="FAIL", part_ids=[5, 10])],
                )
            ]
        }
        findings = [
            {
                "category": "D4",
                "parts": [5, 10],
                "sources": [{"code": "WHEEL_SLIP", "check": "straight_roll"}],
            }
        ]
        rules = diagnostics(findings, report)
        self.assertEqual({r["rule"] for r in rules}, {"D3c", "D4b"})
        self.assertEqual(next(x for x in rules if x["rule"] == "D3c")["parts"], [])

    def test_merged_contacts_and_unconfirmed_items(self):
        self.assertEqual(contact_category(2, 0, 0), "A4a")
        self.assertEqual(contact_category(1, 1, 0), "A4b")
        self.assertEqual(contact_category(0, 1, 0), "A4c")
        self.assertEqual(contact_category(0, 0, 0), "A4d")
        self.assertEqual(contact_category(0, 0, 2), "A4e")
        self.assertEqual(contact_category(1, 0, 1), "A4f")
        finding = dict(
            category="A4",
            parts=[1, 4],
            sources=[
                dict(check="sweep", code="INITIAL_INTERFERENCE"),
                dict(
                    check="static_collision", code="STATIC_COLLISION", evidence={"models": ["3483", "3483"]}
                ),
            ],
        )
        rows = diagnostics([finding], {"results": []})
        self.assertEqual([item["rule"] for item in rows], ["A4a"])
        self.assertIn("REPLACE_TYRE", rows[0]["options"])
        self.assertEqual(
            diagnostics(
                [], {"results": [dict(check="retention", status="UNKNOWN", code="PIN_RETENTION_UNVERIFIED")]}
            ),
            [],
        )
        self.assertEqual(diagnostics([dict(finding, sources=[])], {"results": []}), [])
