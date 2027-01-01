"""Rehearse mixed stack sizes using the production price, queue and receipt checks."""
from contextlib import ExitStack, redirect_stdout
from functools import lru_cache
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_timed_flow import ClockSession, Halt, panel, buyer_image, seller_image
from test_stock_digits import badge
from test_market_digits import simulate
from desktop_worker import Progress
import buyer
import seller


@lru_cache(maxsize=48)
def offer(stage, kind, qty):
    img = buyer_image(stage, kind).resize((960, 540), Image.Resampling.BOX)
    return simulate(img, stage, qty) if qty != 5 else img


def inventory(*sizes):
    image = panel((), len(sizes))
    for col, qty in enumerate(sizes):
        if qty != 5:
            badge(image, col, '' if qty == 1 else str(qty))
    return image


class MixedStackTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        folder = Path(stack.enter_context(TemporaryDirectory()))
        b = self.bot = ClockSession(folder)
        b.lots.clear()
        b.remaining.clear()
        b.d = {n: SimpleNamespace(index=n) for n in range(1,11)}
        self.root = folder
        stack.enter_context(patch('time.monotonic', side_effect=lambda: b.elapsed))

    def test_screen_9_has_four_and_remaining_screens_have_five(self):
        b = self.bot
        screens = {n: inventory(*([4 if n==9 else 5]*3)) for n in range(2,11)}
        screens[1] = seller_image('buy')
        b.shot = screens.__getitem__
        plan = b.scan()
        self.assertEqual(plan[9], (4,4,4))
        self.assertEqual(b.start_plan(plan), dict.fromkeys(range(2,11), 3))
        self.assertEqual(b.budget, 132000)
        screens[9] = inventory(4,4,3)
        with self.assertRaises(Halt):
            b.start_plan(plan)
        self.assertFalse(b.taps)

    def test_seller_confirms_exact_preview_and_records_real_counts(self):
        b = self.bot
        b.remaining = {9:(4,4,4)}
        b.stock = {9:3}
        b.open_rows = {9:()}
        start = inventory(4,4,4)
        preview = simulate(seller_image('sell2'), 'preview', 4)
        listed = simulate(panel((2,),2), 'listed', 4)
        def screen(n):
            self.assertEqual(n,9)
            if (9,545,450) in b.taps: return listed
            if (9,804,468) in b.taps: return preview
            return start
        b.shot = screen
        with patch('seller.editor', return_value=True):
            self.assertEqual(b.prepare(9),2)
        self.assertEqual(b.lots[2,9],4)
        self.assertIn((9,712,468), b.taps)   # MAX
        self.assertNotIn((9,545,450),b.taps)
        with redirect_stdout(io.StringIO()):
            p = Progress(self.root,44,b.remaining,True)
            b._on_event = p
            b.list_group([9],2)
        self.assertEqual(b.taps.count((9,545,450)),1)
        self.assertEqual(b.remaining[9],(4,4))
        self.assertEqual(json.loads(p.path.read_text(encoding='utf8'))['quantity'],4)
        self.assertEqual(b.outstanding(2),(4,))

    def test_changed_seller_quantity_cancels_whole_barrier(self):
        b = self.bot
        b.lots = {(2,2):5,(2,9):4}
        b.remaining = {2:(5,),9:(4,)}
        b.frame = seller_image('sell2')
        with self.assertRaises(Halt):
            b.list_group([2,9],2)
        self.assertFalse(b.sent)
        self.assertFalse(b.taps)

    def test_nine_returns_in_different_order_then_reconcile(self):
        b = self.bot
        b.lots = {(2,n):4 if n==9 else 5 for n in range(2,11)}
        b.confirmed = set(b.lots)
        b.open_rows = {n:(2,) for n in range(2,11)}
        b.budget = 44000
        b.queue.append([2,9,0])
        b.search = lambda k: None
        search = buyer_image('search',2)
        reward = Image.new('RGB',(960,540))
        rows = {5:panel((2,)),4:simulate(panel((2,)),'listed',4)}
        cleared = panel(())
        order = [4]+[5]*8
        def shot(n):
            i = len(b.receipts)
            if n!=1:
                return rows[b.lots[2,n]] if i<9 else cleared
            if not b.taps: return search
            last = b.taps[-1]
            if last==(1,545,450): return reward
            if last==(1,480,514): i+=1
            if i==9: return cleared
            stage = {(1,500,166):'purchase',(1,697,465):'confirm'}.get(last,'listing')
            return offer(stage,2,order[i])
        b.shot = shot
        with patch('seller.search_enabled',return_value=True), \
             patch('seller.reward',side_effect=lambda im: im is reward), \
             patch('seller.listing_open',side_effect=lambda im: im is not reward):
            while b.queue: b.receive()
        self.assertEqual(list(b.receipts.values()),order)
        self.assertEqual(b.received_items,44)
        self.assertEqual(b.outstanding(2),())
        self.assertEqual(b.taps.count((1,545,450)),9)
        self.assertFalse(any(b.open_rows.values()))

    def test_same_total_different_stacks_fail_reconciliation(self):
        b=self.bot
        b.lots={(2,9):4,(2,10):6}
        b.receipts={(2,1):5,(2,2):5}
        with self.assertRaises(Halt):
            b.check_cleared(2,[9,10])
        b.receipts={(2,1):6,(2,2):4}
        b.check_cleared(2,[9,10])

    def test_only_details_must_stabilize_on_the_same_quantity(self):
        b = self.bot
        rows = [offer('listing',2,q) for q in (4,5)]
        with patch.object(b,'shot',side_effect=rows) as shot:
            self.assertIsNone(b.wait_offer(2,(4,5)))
            self.assertEqual(shot.call_count,2)
        details = [offer('purchase',2,q) for q in (4,5,4,4)]
        with patch.object(b,'shot',side_effect=details) as shot:
            self.assertEqual(b.wait_details(2,(4,5)),4)
            self.assertEqual(shot.call_count,4)
        self.assertFalse(b.taps)

    def test_four_item_purchase_uses_dialog_count_despite_five_item_listing(self):
        b = self.bot
        b.lots = {(2,9):4}
        b.confirmed = set(b.lots)
        b.budget = 4*seller.PRICE
        row = offer('listing',2,5)
        details = offer('purchase',2,4).copy()
        confirm = offer('confirm',2,4).copy()
        details.paste('red',(710,169,762,183))
        # The white dialog panel looks like loading to the list detector.
        details.paste('white',(465,233,538,302))
        self.assertTrue(seller.loading(details))
        confirm.paste('red',(553,217,615,233))
        frames = [row,row,details,details,confirm,confirm,confirm]
        with patch.object(b,'shot',side_effect=frames),patch.object(b,'settle') as settle:
            b.buy_one(2,1)
        self.assertEqual(b.taps,[(1,500,166),(1,697,465),(1,545,450)])
        settle.assert_called_once_with(2,1,4)

    def test_changed_confirmation_or_exhausted_size_blocks_purchase(self):
        b = self.bot
        b.lots = {(2,9):4,(2,2):5}
        b.confirmed = set(b.lots)
        b.budget = 9000
        listing,details,confirm = [offer(stage,2,4) for stage in ('listing','purchase','confirm')]
        seq = [listing]*2+[details]*2+[confirm]*2+[offer('confirm',2,5)]
        with patch.object(b,'shot',side_effect=seq),self.assertRaises(Halt):
            b.buy_one(2,1)
        self.assertFalse(b.sent)
        b.receipts[2,1] = 4
        b.taps.clear()
        b.shot = lambda n: details if b.taps else listing
        with self.assertRaises(Halt):
            b.buy_one(2,2)
        self.assertEqual(b.taps,[(1,500,166)])
        self.assertFalse(b.sent)
        self.assertEqual(b.received_items,4)

    def test_only_dialogs_require_quantity_and_all_stages_require_unit(self):
        totals={'listing':(478,155,563,181),'purchase':(710,169,762,183),
                'confirm':(553,217,615,233)}
        for qty in (1,2,3,4,6,10,50,100):
            for stage in ('listing','purchase','confirm'):
                with self.subTest(stage=stage,qty=qty):
                    im=offer(stage,3,qty)
                    self.assertTrue(buyer.matches(im,stage,3,qty))
                    self.assertFalse(buyer.matches(im,stage,4,qty))
                    self.assertEqual(buyer.matches(im,stage,3,5),stage=='listing')
                    changed=im.copy()
                    changed.paste('red',totals[stage])
                    if stage=='listing':
                        changed.paste('red',(212,178,223,190))
                        self.assertTrue(buyer.matches(changed,stage,3))
                    self.assertTrue(buyer.matches(changed,stage,3,qty))
                    wrong=im.copy()
                    wrong.paste('black',buyer._BOXES[stage]['unit'])
                    self.assertFalse(buyer.matches(wrong,stage,3,qty))


if __name__=='__main__':
    unittest.main()
