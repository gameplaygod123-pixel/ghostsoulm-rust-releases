"""Seller editor recovery on synthetic screens, without emulator access."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import sys
import unittest

from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_timed_flow import ClockSession, Halt, panel, seller_image
from test_market_digits import simulate
import seller


class SellerRecoveryTests(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        root=Path(stack.enter_context(TemporaryDirectory()))
        self.b=b=ClockSession(root)
        b.open_rows={9:(3,)}
        b.lots={(3,9):4}
        b.confirmed={(3,9)}
        b.sent={(3,9)}
        self.blank=seller_image('blank-editor')
        self.listed=simulate(panel((3,)),'listed',4)
        self.close=(9,867,41)
        self.events=[]
        b._on_event=self.events.append
        stack.enter_context(patch('time.monotonic',side_effect=lambda:b.elapsed))

    def test_controls_and_zero_amounts_are_required_together(self):
        for size in ((960,540),(1920,1080)):
            im=self.blank.resize(size,Image.Resampling.BILINEAR)
            self.assertTrue(seller.unpriced_editor(im))
            self.assertFalse(seller.editor(im))
            for x,y in ((866,41),(649,57),(501,150),(469,412),(711,470),
                        (801,407),(833,103),(843,184)):
                with self.subTest(size=size,x=x):
                    wrong=im.copy()
                    wrong.paste('black',tuple(v*size[0]//960 for v in (x-9,y-9,x+9,y+9)))
                    self.assertFalse(seller.unpriced_editor(wrong))
        for im in (None,Image.new('RGB',(480,270)),self.listed,panel(()),
                   seller_image('sell3'),seller_image('list'),seller_image('buy')):
            self.assertFalse(seller.unpriced_editor(im))

    def test_timed_armor_wave_rechecks_original_four_stack(self):
        b=self.b
        b.shot=lambda n:self.listed if b.taps else self.blank
        b.reconcile()
        self.assertEqual(b.taps,[self.close])
        self.assertEqual([e['event'] for e in self.events],
                         ['seller_editor_close','seller_panel_restored'])
        self.assertEqual(b.open_rows,{9:(3,)})
        self.assertEqual(b.sent,{(3,9)})
        self.assertEqual(b.outstanding(3),(4,))
        self.assertFalse(b.receipts)

    def test_single_round_waits_for_late_close_and_verifies_the_row(self):
        b=self.b
        b.shot=lambda n:self.blank if b.elapsed<1.2 else self.listed
        self.assertEqual(b.seller_progress(3,{9},0),{9})
        self.assertEqual(b.taps,[self.close])
        self.assertFalse(b.receipts)

    def test_missing_row_after_close_still_blocks_purchase(self):
        b=self.b
        empty=panel(())
        b.shot=lambda n:empty if b.taps else self.blank
        with self.assertRaisesRegex(Halt,'จอ 9'):
            b.reconcile()
        self.assertEqual(b.taps,[self.close])
        self.assertEqual(b.open_rows,{9:(3,)})
        self.assertFalse(b.receipts)

    def test_after_purchase_only_matching_clearance_can_finish(self):
        b=self.b
        empty=panel(())
        b.shot=lambda n:empty if b.taps else self.blank
        self.assertEqual(b.reconcile(paid=3,received=1),(9,))
        self.assertEqual(b.open_rows,{9:()})
        self.assertEqual(b.taps,[self.close])

    def test_no_tap_on_transient_or_nonzero_or_confirmation_or_dry_run(self):
        b=self.b
        priced=self.blank.copy()
        priced.paste('white',(802,178,826,191))
        preview=seller_image('sell3')
        for changed in (self.listed,priced,preview):
            with patch.object(b,'shot',side_effect=[self.blank,changed]):
                self.assertIs(b.seller_panel(9),changed)
        b.frame=self.blank
        self.assertIs(b.seller_panel(1),self.blank)
        b.live=False
        self.assertIs(b.seller_panel(9),self.blank)
        self.assertFalse(b.taps)

    def test_retry_once_and_stop_on_persistent_editor(self):
        b=self.b
        b.frame=self.blank
        with self.assertRaisesRegex(Halt,'จอ 9'):
            b.reconcile()
        self.assertEqual(b.taps,[self.close]*2)
        self.assertTrue((b.log/'unresolved-9.png').is_file())
        self.assertEqual(b.sent,{(3,9)})
        self.assertFalse(b.receipts)

    def test_wrong_item_open_is_closed_before_retrying_verified_stock(self):
        b=self.b
        b.stock={9:1}
        b.open_rows={9:()}
        original=panel((),stock=1)
        chest=self.blank.copy()
        # Only the ordinary chest icon and editor background permit typing.
        chest.paste((230,230,230),(100,145,260,345))
        chest.paste((220,83,63),(751,382,853,434))
        chest.paste(self.blank.crop((769,389,838,428)),(769,389))
        rect=(110,45,158,95)
        chest.paste(seller_image('sell2').crop(rect),rect)
        self.assertTrue(seller.editor(chest))
        def shot(n):
            if not b.taps or b.taps[-1]==self.close: return original
            return self.blank if len(b.taps)==1 else chest
        b.shot=shot
        b.open_chest_editor(9)
        self.assertEqual(b.taps,[(9,587,135),self.close,(9,587,135)])

    def test_stop_between_frames_prevents_tap(self):
        b=self.b
        def stopped(n):
            b.stop.set()
            return self.blank
        b.shot=stopped
        with self.assertRaises(Halt):
            b.seller_panel(9)
        self.assertFalse(b.taps)


if __name__=='__main__':
    unittest.main()
