"""Offline seller review tests. The review and actual listing are separate taps."""
from contextlib import ExitStack
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_market_digits import _render
from test_timed_flow import ClockSession, Halt, panel, seller_image
import seller


class ReviewRetryTests(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        b=self.b=ClockSession(Path(stack.enter_context(TemporaryDirectory())))
        stack.enter_context(patch('time.monotonic',side_effect=lambda:b.elapsed))
        self.form=seller_image('filled-editor')
        self.review=seller_image('sell2')
        self.open=(2,804,468)
        self.events=[]
        b._on_event=self.events.append

    def test_count_and_unit_required_for_retries(self):
        with Image.open(seller.ROOT/'market-data'/'digits.png') as f:
            glyphs=f.convert('L')
        for n in (1,4,5,6,10,15,50,100,999):
            rgb=np.array(self.form,dtype=np.float32)
            rgb[137:157,807:850]=235
            text=str(n)
            _render(rgb,glyphs,text,843.5-7.7*(len(text)-1),146.5,7.7,.8)
            im=Image.fromarray(rgb.astype(np.uint8))
            with self.subTest(qty=n):
                self.assertTrue(seller.retry_editor(im,self.form,n))
                self.assertFalse(seller.retry_editor(im,self.form,4 if n==5 else 5))
        for size in ((960,540),(1920,1080)):
            im=self.form.resize(size,Image.Resampling.BILINEAR)
            self.assertTrue(seller.retry_editor(im,im,5))
            bad=im.copy()
            scale=size[0]//960
            bad.paste('black',tuple(scale*p for p in (826,182,829,188)))
            self.assertFalse(seller.retry_editor(bad,im,5))

    def test_lost_first_or_second_review_tap_only_confirms_once(self):
        for success in (2,3):
            with self.subTest(success=success):
                b=self.b
                b.taps.clear()
                b.sent.clear()
                b.confirmed.clear()
                self.events.clear()
                b.open_rows={2:()}
                b.remaining={2:(5,)}
                b.stock={2:1}
                b.lots.clear()
                start=panel((),1)
                listed=panel((2,))
                def shot(n):
                    self.assertEqual(n,2)
                    if not b.taps: return start
                    if (2,545,450) in b.taps: return listed
                    return self.review if b.taps.count(self.open)>=success else self.form
                b.shot=shot
                self.assertEqual(b.prepare(2),2)
                self.assertFalse(b.sent)
                self.assertEqual(b.taps.count(self.open),success)
                self.assertEqual(b.taps.count((2,587,135)),1)
                self.assertEqual(b.taps.count((2,712,468)),1)
                self.assertEqual(b.taps.count((2,465,408)),1)
                self.assertEqual([e['attempt'] for e in self.events if e['event']=='seller_preview_retry'],
                                 list(range(2,success+1)))
                b.list_one(2,2)
                self.assertEqual(b.taps.count((2,545,450)),1)
                self.assertEqual(b.confirmed,{(2,2)})

    def test_slow_transition_or_single_missed_frame_never_retaps(self):
        b=self.b
        def shot(n):
            if b.elapsed<1.6: return self.form
            if b.elapsed<1.85: return self.review
            if b.elapsed<2.5: return self.form
            return self.review
        b.shot=shot
        self.assertEqual(b.open_sale_preview(2,5)[0],2)
        self.assertEqual(b.taps,[self.open])
        self.assertGreaterEqual(b.elapsed,2.5)

    def test_changed_editor_or_unrecognized_popup_does_not_retry(self):
        b=self.b
        for field in ((173,45,411,78),(800,175,851,196),(829,138,849,156),
                      (749,445,858,493),(108,46,162,110),(578,46,731,72)):
            with self.subTest(field=field):
                b.taps.clear()
                bad=self.form.copy()
                bad.paste('black',field)
                b.shot=lambda n:bad if b.taps else self.form
                with self.assertRaisesRegex(Halt,'จอ 2'):
                    b.open_sale_preview(2,5)
                self.assertEqual(b.taps,[self.open])
        wrong=self.review.copy()
        wrong.paste('red',(582,273,620,292))
        b.taps.clear()
        b.shot=lambda n:wrong if b.taps else self.form
        with self.assertRaises(Halt):
            b.open_sale_preview(2,5)
        self.assertEqual(b.taps,[self.open])
        self.assertFalse(b.sent)

    def test_stuck_editor_is_bounded_and_saves_diagnostics(self):
        b=self.b
        b.frame=self.form
        with self.assertRaisesRegex(Halt,'กดเปิด 3 ครั้ง'):
            b.open_sale_preview(2,5)
        self.assertEqual(b.taps,[self.open]*3)
        self.assertLess(b.elapsed,11)
        self.assertTrue(list(b.log.glob('check-2-*.png')))
        self.assertFalse(b.sent)

    def test_no_preview_input_on_buyer_or_excluded_screen_or_dry_run(self):
        b=self.b
        b.d={1:None,2:None}
        b.frame=self.form
        for screen in (1,3):
            with self.assertRaises(Halt):
                b.open_sale_preview(screen,5)
        b.live=False
        with self.assertRaises(Halt):
            b.open_sale_preview(2,5)
        self.assertFalse(b.taps)

    def test_stop_before_retry_does_not_send_another_tap(self):
        b=self.b
        def stop_on_retry(n):
            if b.elapsed>1.45: b.stop.set()
            return self.form
        b.shot=stop_on_retry
        with self.assertRaisesRegex(Halt,'หยุดตามคำสั่ง'):
            b.open_sale_preview(2,5)
        self.assertEqual(b.taps,[self.open])
        self.assertFalse(b.sent)


if __name__=='__main__':
    unittest.main()
