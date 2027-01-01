"""Offline tests for continuous purchases and end-of-batch seller proof."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_timed_flow import ClockSession, Halt, buyer_image, panel
from test_portable import seller_image
from PIL import Image
import seller


def listing(kind=2):
    im=buyer_image('listing',kind)
    im.paste('black',(1430,20,1740,98))
    return im


class BatchTests(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.b=b=ClockSession(Path(stack.enter_context(TemporaryDirectory())))
        stack.enter_context(patch('time.monotonic',side_effect=lambda:b.elapsed))
        self.events=[]
        b._on_event=self.events.append

    def test_scan_only_checks_tabs_and_stock_without_reading_gold(self):
        b=self.b
        b.d={n:type('Screen',(),{'index':n})() for n in range(1,11)}
        buy=seller_image('buy')
        buy.paste('black',(720,0,880,49))
        sell=panel((),3)
        b.shot=lambda n:buy if n==1 else sell
        with patch('balance.read_gold',side_effect=AssertionError('unexpected header read')):
            self.assertEqual(b.scan(),{n:(5,5,5) for n in range(2,11)})
            b.check_market()
            buy.paste('black',(0,58,930,92))
            with self.assertRaises(Halt): b.scan()
        self.assertFalse(b.taps)

    def test_nine_reward_proofs_and_no_seller_io_between_them(self):
        b=self.b
        b.queue.append([2,9,0])
        b.open_rows={n:(3,2) for n in range(2,11)}
        b.confirmed={(2,n) for n in b.open_rows}
        b.budget=45000
        b.search=lambda k:None
        search=buyer_image('search',2)
        purchase=buyer_image('purchase',2)
        confirm=buyer_image('confirm',2)
        banner=Image.new('RGB',(960,540))
        old,new=panel((3,2)),panel((3,))
        offers=[listing() for i in range(10)]
        seller_reads=[]
        def shot(n):
            charged=b.taps.count((1,545,450))
            if n!=1:
                seller_reads.append(charged)
                return new if charged==9 else old
            if not b.taps:return search
            last=b.taps[-1]
            if last==(1,545,450):return banner
            if last==(1,500,166):return purchase
            if last==(1,697,465):return confirm
            return offers[charged]
        b.shot=shot
        times={}
        b._on_event=lambda e:(self.events.append(e),times.update({(e['event'],e.get('ordinal')):b.elapsed}))
        with patch('seller.search_enabled',return_value=True), \
             patch('seller.reward',side_effect=lambda im:im is banner), \
             patch('seller.listing_open',side_effect=lambda im:im in offers):
            while b.queue:b.receive()
        self.assertEqual(set(seller_reads),{0,9})
        self.assertEqual(b.taps.count((1,545,450)),9)
        self.assertEqual(b.taps.count((1,500,166)),9)
        self.assertEqual(b.taps.count((1,480,514)),9)
        self.assertEqual(b.receipts,{(2,i):5 for i in range(1,10)})
        self.assertEqual(b.received_items,45)
        self.assertEqual(b.open_rows,{n:(3,) for n in range(2,11)})
        self.assertEqual([e['price'] for e in self.events if e['event']=='paid'],[5000]*9)
        self.assertEqual([e['cleared'] for e in self.events if e['event']=='seller_check'],
                         [list(range(2,11))])
        for i in range(1,9):
            self.assertLess(times['offer_open',i+1]-times['paid',i],.1)

    def test_unchanged_total_cannot_hide_reordered_inventory(self):
        b=self.b
        plan={2:(3,5),3:(6,)}
        b.scan=lambda:{2:(5,3),3:(6,)}
        with self.assertRaises(Halt):
            b.run(plan)
        self.assertFalse(b.taps)
        self.assertFalse(b.sent)

    def test_receipts_consume_only_the_matching_size_and_kind(self):
        b=self.b
        b.lots={(2,2):3,(2,3):7,(2,4):3,(3,2):7,(2,5):8}
        b.confirmed={(2,2),(2,3),(2,4),(3,2)}
        self.assertCountEqual(b.outstanding(2),(3,7))
        b.receipts[2,1]=7
        b.receipts[2,2]=3
        self.assertEqual(b.outstanding(2),(3,))
        self.assertEqual(b.outstanding(3),(7,))
        self.assertEqual(b.received_items,10)
        b.receipts[2,3]=3
        self.assertEqual(b.outstanding(2),())
        b.receipts[2,3]=7
        with self.assertRaises(Halt):
            b.outstanding(2)

    def test_larger_offer_exceeding_the_remaining_budget_is_never_opened(self):
        b=self.b
        b.lots={(2,2):3,(2,3):7}
        b.confirmed=set(b.lots)
        b.receipts[2,1]=3
        b.budget=9*seller.PRICE
        with patch.object(b,'wait_details') as details,self.assertRaises(Halt):
            b.buy_one(2,2)
        details.assert_not_called()
        self.assertFalse(b.taps)
        self.assertFalse(b.sent)

    def test_actual_quantity_rechecks_budget_before_advancing_to_confirm(self):
        b=self.b
        b.lots={(2,2):3,(2,3):5}
        b.confirmed=set(b.lots)
        b.budget=4*seller.PRICE
        row=listing()
        details=buyer_image('purchase',2)
        with patch.object(b,'shot',side_effect=[row,row,details,details]),self.assertRaises(Halt):
            b.buy_one(2,1)
        self.assertEqual(b.taps,[(1,500,166)])
        self.assertFalse(b.sent)
        self.assertFalse(b.receipts)

    def test_next_price_changed_after_previous_reward(self):
        b=self.b
        b.budget=10000
        b.confirmed={(2,2),(2,3)}
        b.frame=listing()
        b.sent.add(('buy',2,1))
        with patch('seller.reward',side_effect=lambda im:not b.taps), \
             patch('seller.listing_open',side_effect=lambda im:bool(b.taps)):
            b.settle(2,1,5)
            b.frame.paste('red',(1390,310,1420,354))
            with self.assertRaisesRegex(Halt,'unit'):
                b.buy_one(2,2)
        self.assertEqual(b.receipts,{(2,1):5})
        self.assertEqual(b.taps,[(1,480,514)]+[(1,870,512)]*2)

    def test_partial_update_refreshes_only_uncleared_sellers(self):
        b=self.b
        b.open_rows={2:(4,3),3:(4,3),4:(4,)}
        old,done=panel((4,3)),panel((4,))
        b.shot=lambda n:old if n==3 and not b.taps else done
        b.reconcile(paid=3,received=2)
        self.assertEqual(b.open_rows,{2:(4,),3:(4,),4:(4,)})
        self.assertEqual(b.taps,[(3,445,512)])

    def test_inconsistent_cleared_sellers_are_not_accepted(self):
        b=self.b
        b.open_rows={2:(3,2),3:(3,2),4:(3,2)}
        old,done=panel((3,2)),panel((3,))
        b.shot=lambda n:old if n==(4 if b.elapsed<.05 else 2) else done
        b.reconcile(paid=2,received=2)
        self.assertGreaterEqual(b.elapsed,.2)
        self.assertEqual(b.open_rows,{2:(3,2),3:(3,),4:(3,)})

    def test_unmatched_batch_cannot_continue(self):
        b=self.b
        b.open_rows={2:(3,2),3:(3,2),4:(3,2)}
        b.frame=panel((3,))
        with self.assertRaises(Halt):
            b.reconcile(paid=2,received=2)
        b.frame=panel((2,))
        with self.assertRaises(Halt):
            b.reconcile(paid=2,received=3)
        self.assertFalse(b.taps)
        self.assertFalse(self.events)

    def test_single_round_checks_all_sellers_after_batch(self):
        b=self.b
        old,new=panel((2,)),panel(())
        b.shot=lambda n:old if n==2 and not b.taps else new
        self.assertEqual(b.seller_progress(2,{2,3,4},3),set())
        self.assertEqual(b.taps,[(2,445,512)])
        self.assertEqual(self.events[-1]['cleared'],[2,3,4])


if __name__=='__main__':
    unittest.main()
