"""Offline checks for repeated names, seller slot shifts and receipt history."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import sys
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_timed_flow import ClockSession, Halt, panel, seller_image
from test_market_digits import simulate
from test_stock_digits import grid
import seller


def review(qty):
    return simulate(seller_image('sell2'), 'preview', qty)


class RepeatStackTests(unittest.TestCase):
    def setUp(self):
        ctx=ExitStack()
        self.addCleanup(ctx.close)
        self.b=b=ClockSession(Path(ctx.enter_context(TemporaryDirectory())))
        ctx.enter_context(patch('time.monotonic',side_effect=lambda:b.elapsed))
        b.lots.clear()
        b.open_rows={6:()}
        b.d={1:None,6:None}
        self.editor=seller_image('filled-editor')
        self.confirm=(6,545,450)
        self.cancel=(6,410,450)

    def test_repeated_kind_needs_verified_previous_batch(self):
        b=self.b
        stacks=(50,49,50,3)
        b.remaining={6:stacks}
        b.stock={6:len(stacks)}
        b.budget=sum(stacks)*seller.PRICE
        for i,q in enumerate(stacks):
            stock=grid(stacks[i:])
            preview=review(q)
            listed=simulate(panel((2,)), 'listed', q)
            start=len(b.taps)
            def shot(n):
                taps=b.taps[start:]
                if self.confirm in taps: return listed
                if (6,804,468) in taps: return preview
                return self.editor if taps else stock
            b.shot=shot
            self.assertEqual(b.prepare(6),2)
            b.list_one(6,2)
            self.assertEqual(b.taps.count(self.confirm),i+1)
            self.assertEqual(b.outstanding(2),(q,))
            with self.assertRaises(Halt):
                b.list_one(6,2)
            self.assertEqual(b.taps.count(self.confirm),i+1)
            b.receipts[2,i+1]=q
            b.check_cleared(2,[6])
            self.assertFalse(b.outstanding(2))
        self.assertEqual(len(b.sent),4)
        self.assertEqual(b.confirmed,b.cleared)
        self.assertEqual(b.received_items,sum(stacks))
        self.assertEqual(len(list(b.log.glob('listed-*.png'))),4)

    def test_timed_pending_duplicate_backs_out_and_waits_for_first(self):
        b=self.b
        b.remaining={6:(49,)}
        b.stock={6:1}
        b.lots[2,6]=50
        b.sent.add((2,6))
        b.confirmed.add((2,6))
        b.open_rows[6]=(2,)
        b.queue.append([2,1,60.])
        stock=grid((49,))
        listed=simulate(panel((2,)), 'listed', 50)
        stock.paste(listed.crop((0,0,540,540)), (0,0))
        preview=review(49)
        def shot(n):
            if n==1: return seller_image('buy')
            if (6,867,41) in b.taps or not b.taps: return stock
            if self.cancel in b.taps: return self.editor
            return preview if (6,804,468) in b.taps else self.editor
        b.shot=shot
        b.offer_wave()
        self.assertTrue(b.drain_before_wave)
        self.assertEqual(b.lot_size(2,6),50)
        self.assertEqual(b.remaining[6],(49,))
        self.assertEqual(b.taps.count(self.cancel),1)
        self.assertNotIn(self.confirm,b.taps)

    def test_unknown_name_stays_in_inventory_then_next_slot_sells(self):
        b=self.b
        b.remaining={6:(50,30)}
        b.stock={6:2}
        b.budget=80000
        first=review(50)
        first.paste(first.crop(seller._NAME).transpose(Image.Transpose.FLIP_LEFT_RIGHT),seller._NAME)
        second=review(30)
        stock=grid((50,30))
        listed=simulate(panel((2,)), 'listed',30)
        def shot(n):
            if self.confirm in b.taps: return listed
            if (6,668,135) in b.taps:
                return second if b.taps.count((6,804,468))==2 else self.editor
            if (6,867,41) in b.taps or not b.taps: return stock
            if self.cancel in b.taps: return self.editor
            return first if (6,804,468) in b.taps else self.editor
        b.shot=shot
        self.assertEqual(b.prepare(6),2)
        self.assertEqual(b.skipped,{6:(50,)})
        self.assertEqual(b.budget,30000)
        self.assertEqual(b.remaining[6],(30,))
        self.assertEqual(b.taps.count(self.cancel),1)
        self.assertEqual(b.taps.count((6,668,135)),1)
        self.assertFalse(b.sent)
        b.list_one(6,2)
        self.assertEqual(b.outstanding(2),(30,))
        self.assertEqual(b.taps.count(self.confirm),1)

    def test_bad_price_or_changing_title_is_never_skip_evidence(self):
        good=review(50)
        other=good.copy()
        other.paste(good.crop(seller._NAME).transpose(Image.Transpose.FLIP_LEFT_RIGHT),seller._NAME)
        self.assertFalse(seller.unsupported_review(other,50,good))
        self.assertFalse(seller.unsupported_review(other,49,other))
        for rect in ((578,271,620,293),(355,435,466,463),seller._NAME):
            broken=other.copy()
            broken.paste('white',rect)
            self.assertFalse(seller.unsupported_review(broken,50,broken))


if __name__=='__main__':
    unittest.main()
