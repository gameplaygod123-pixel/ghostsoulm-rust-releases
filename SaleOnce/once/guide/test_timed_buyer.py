"""Replay timed buyer checks using only the shipped UI patches."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_portable import KINDS, POSITIONS, buyer, buyer_image


def sizes(image):
    yield image
    yield image.resize((960, 540), Image.Resampling.BOX)


class TimedBuyerChecks(unittest.TestCase):
    def test_native_search_icon_still_requires_first_row_and_correct_name(self):
        image = buyer_image("search", 2).resize((960, 540), Image.Resampling.BOX)
        with Image.open(buyer._DATA / "search-icon-540.png") as icon:
            self.assertEqual(icon.size, (50, 52))
            image.paste(icon, (244, 141))
        self.assertTrue(buyer.matches(image, "search", 2))
        for other in (3, 4):
            self.assertEqual(buyer.mismatch(image, "search", other), "name")
        with patch.object(buyer, "_native_search_icon", return_value=None):
            self.assertEqual(buyer.mismatch(image, "search", 2), "icon")
        # Leave an intact icon on the next row, but exceed the RGB tolerance
        # by just one level in a single channel of the first row.
        image.paste(image.crop((244, 141, 294, 193)), (244, 204))
        point = (269, 167)
        r, g, b = image.getpixel(point)
        step = 1 if r < 250 else -1
        image.putpixel(point, (r + step * 5, g, b))
        self.assertTrue(buyer.matches(image, "search", 2))
        image.putpixel(point, (r + step * 6, g, b))
        self.assertEqual(buyer.mismatch(image, "search", 2), "icon")

    def test_search_ignores_only_the_lower_tab_edge(self):
        for kind in KINDS:
            for image in sizes(buyer_image("search", kind)):
                with self.subTest(kind=kind, size=image.size):
                    scale = image.width // 960
                    # The left category panel can show through below the Buy tab.
                    edge = (56, 90, 138, 92)
                    image.paste((77, 95, 116), tuple(scale*x for x in edge))
                    self.assertEqual(buyer.mismatch(image, "search", kind), "")
                    for other in set(KINDS) - {kind}:
                        self.assertEqual(buyer.mismatch(image, "search", other), "name")
                    for field, box in (("tab", (80, 89, 120, 90)),
                                       ("tab", (80, 63, 110, 87)),
                                       ("head", (365, 98, 430, 124)),
                                       ("icon", (253, 150, 285, 186)),
                                       ("name", (300, 155, 380, 176))):
                        changed = image.copy()
                        changed.paste("black", tuple(scale*x for x in box))
                        self.assertEqual(buyer.mismatch(changed, "search", kind), field)

    def test_stage_kind_and_diagnostics_agree(self):
        for stage in POSITIONS:
            for actual in KINDS:
                for image in sizes(buyer_image(stage, actual)):
                    for expected in KINDS:
                        with self.subTest(stage=stage, kind=actual, expected=expected, size=image.size):
                            reason = buyer.mismatch(image, stage, expected)
                            self.assertEqual(reason, "" if expected == actual else "name")
                            self.assertEqual(buyer.matches(image, stage, expected), reason == "")

    def test_unit_price_and_dialog_count_must_match_independently(self):
        counts = {"purchase": (675,137,770,161), "confirm": (538,187,618,212)}
        for stage in ("listing", "purchase", "confirm"):
            fields = {"unit": buyer._BOXES[stage]["unit"]}
            if stage in counts:
                fields["qty"] = counts[stage]
            for field, (x, y, right, bottom) in fields.items():
                full = buyer_image(stage, 2)
                full.paste((0, 0, 0), (2*x+2, 2*y+2, 2*right-2, 2*bottom-2))
                for image in sizes(full):
                    with self.subTest(stage=stage, field=field, size=image.size):
                        self.assertEqual(buyer.mismatch(image, stage, 2), field)
                        self.assertFalse(buyer.matches(image, stage, 2))

    def test_buy_ignores_total_and_badges_even_at_crop_edges(self):
        totals = {"listing": (437,149,590,188), "purchase": (674,163,770,190),
                  "confirm": (538,212,618,238)}
        badges = {"listing": (210,175,225,191), "purchase": (258,161,272,179)}
        for stage, total in totals.items():
            for original in sizes(buyer_image(stage, 2)):
                image = original.copy()
                scale = image.width // 960
                with self.subTest(stage=stage, size=image.size):
                    image.paste("black", tuple(scale*x for x in total))
                    if stage in badges:
                        image.paste("red", tuple(scale*x for x in badges[stage]))
                    self.assertTrue(buyer.matches(image, stage, 2))
                    image.paste("black", tuple(scale*x for x in buyer._BOXES[stage]["unit"]))
                    self.assertFalse(buyer.matches(image, stage, 2))

    def test_price_cannot_be_taken_from_a_different_row(self):
        full = buyer_image("listing", 2)
        # The next row is acceptable but the first row shows the total
        # in the unit-price column. Never mix evidence from different rows.
        full.paste(full.crop((332, 270, 1520, 390)), (332, 394))
        full.paste(full.crop((874, 298, 1174, 376)), (1208, 298))
        for image in sizes(full):
            self.assertEqual(buyer.mismatch(image, "listing", 2), "unit")
            self.assertFalse(buyer.matches(image, "listing", 2))

    def test_single_altered_stroke_and_shifted_price_fail_closed(self):
        for image in sizes(buyer_image("listing", 3)):
            scale = image.width // 960
            altered = image.copy()
            altered.paste((255, 255, 255), tuple(scale*i for i in (706, 164, 708, 171)))
            self.assertEqual(buyer.mismatch(altered, "listing", 3), "unit")
            shifted = image.copy()
            area = tuple(scale*i for i in (604, 149, 754, 188))
            shifted.paste(image.crop(area), (area[0]+scale, area[1]))
            self.assertEqual(buyer.mismatch(shifted, "listing", 3), "unit")

    def test_invalid_inputs_and_missing_reference(self):
        full = buyer_image("listing", 4)
        self.assertEqual(buyer.mismatch(None, "listing", 4), "image")
        self.assertEqual(buyer.mismatch(full, "listing", 1), "kind")
        self.assertEqual(buyer.mismatch(full, "unknown", 4), "stage")
        with patch.object(buyer, "_samples", side_effect=OSError("missing")):
            self.assertEqual(buyer.mismatch(full, "listing", 4), "sort")
            self.assertFalse(buyer.matches(full, "listing", 4))


if __name__ == "__main__":
    unittest.main()
