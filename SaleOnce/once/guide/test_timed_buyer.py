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
    def test_stage_kind_and_diagnostics_agree(self):
        for stage in POSITIONS:
            for actual in KINDS:
                for image in sizes(buyer_image(stage, actual)):
                    for expected in KINDS:
                        with self.subTest(stage=stage, kind=actual, expected=expected, size=image.size):
                            reason = buyer.mismatch(image, stage, expected)
                            self.assertEqual(reason, "" if expected == actual else "name")
                            self.assertEqual(buyer.matches(image, stage, expected), reason == "")

    def test_numeric_fields_must_match_independently(self):
        for stage in ("listing", "purchase", "confirm"):
            for field in ("qty", "total", "unit"):
                x, y, right, bottom = buyer._BOXES[stage][field]
                full = buyer_image(stage, 2)
                full.paste((0, 0, 0), (2*x+2, 2*y+2, 2*right-2, 2*bottom-2))
                for image in sizes(full):
                    with self.subTest(stage=stage, field=field, size=image.size):
                        self.assertEqual(buyer.mismatch(image, stage, 2), field)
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
