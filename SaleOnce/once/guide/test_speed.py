"""Exercise accelerated UI polling without any device or purchase access."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch
from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_timed_flow import ClockSession, Halt, panel, buyer_image
import seller

class FastChecks(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.b=b=ClockSession(Path(stack.enter_context(TemporaryDirectory())))
        stack.enter_context(patch('time.monotonic',side_effect=lambda:b.elapsed))
        b.budget=seller.PRICE*5
        b.confirmed={(2,2)}

    def test_slow_popups_still_need_two_matching_frames_and_final_recheck(self):
        b=self.b
        images={s:buyer_image(s,2).resize((960,540),Image.Resampling.BOX)
                for s in ('listing','purchase','confirm')}
        wrong=buyer_image('purchase',3).resize((960,540),Image.Resampling.BOX)
        frames=[images['listing']]*2 + [images['listing'],images['purchase'],wrong,
                images['purchase'],images['purchase'],images['purchase'],
                images['confirm'],images['confirm'],images['confirm']]
        seen=[]
        def next_frame(n):
            seen.append(len(b.taps))
            return frames.pop(0)
        with patch.object(b,'shot',side_effect=next_frame),patch.object(b,'settle') as settle:
            b.buy_one(2,1)
        self.assertFalse(frames)
        self.assertEqual(seen,[0,0,1,1,1,1,1,2,2,2,2])
        self.assertEqual(b.taps,[(1,500,166),(1,697,465),(1,545,450)])
        settle.assert_called_once_with(2,1,5)

    def test_dialog_changed_just_before_payment(self):
        b=self.b
        stages=['listing']*2+['purchase']*2+['confirm']*2
        frames=[buyer_image(x,2) for x in stages]+[buyer_image('confirm',4)]
        with patch.object(b,'shot',side_effect=frames):
            with self.assertRaises(Halt):b.buy_one(2,1)
        self.assertFalse(b.sent)
        self.assertNotIn((1,545,450),b.taps)

    def test_stop_during_final_price_check_prevents_confirmation(self):
        b=self.b
        frames=[buyer_image(stage,2) for stage in
                ('listing','listing','purchase','purchase','confirm','confirm','confirm')]
        def shot(n):
            frame=frames.pop(0)
            if not frames:
                b.stop.set()
            return frame
        with patch.object(b,'shot',side_effect=shot),self.assertRaises(Halt):
            b.buy_one(2,1)
        self.assertTrue(b.stop.is_set())
        self.assertFalse(b.sent)
        self.assertEqual(b.taps,[(1,500,166),(1,697,465)])

    def test_listing_ignores_unreadable_and_changing_header(self):
        b=self.b
        row=buyer_image('listing',2)
        changed=row.copy()
        changed.paste('white',(1480,10,1750,96))
        with patch.object(b,'shot',side_effect=[row,changed]) as shot:
            b.wait_offer(2,(5,))
        self.assertEqual(shot.call_count,2)
        self.assertFalse(b.taps)

    def test_changed_quantity_or_unit_in_final_recheck_prevents_payment(self):
        b=self.b
        for field,rect in (('qty',(1214,388,1232,410)), ('unit',(1160,484,1220,508))):
            with self.subTest(field=field):
                b.taps.clear()
                frames=[buyer_image(stage,2) for stage in
                        ('listing','listing','purchase','purchase','confirm','confirm','confirm')]
                frames[-1].paste('red',rect)
                with patch.object(b,'shot',side_effect=frames),self.assertRaises(Halt):
                    b.buy_one(2,1)
                self.assertFalse(b.sent)
                self.assertEqual(b.taps,[(1,500,166),(1,697,465)])

    def test_recent_receipt_rechecks_the_next_price_before_opening(self):
        b=self.b
        row=buyer_image('listing',2)
        wrong=row.copy()
        wrong.paste('red',(1370,312,1430,358))
        b._paid_row=(2,b.elapsed)
        with patch.object(b,'shot',side_effect=[wrong,row,row]) as shot:
            b.wait_offer(2,(5,))
        self.assertEqual(shot.call_count,3)
        self.assertFalse(b.taps)

    def test_ignored_badge_and_totals_allow_a_normal_five_stack_purchase(self):
        b=self.b
        row=buyer_image('listing',2)
        details=buyer_image('purchase',2)
        confirm=buyer_image('confirm',2)
        row.paste('black',(422,348,446,380))
        row.paste('red',(930,310,1130,365))
        details.paste('red',(1390,340,1526,370))
        confirm.paste('red',(1120,435,1220,464))
        frames=[row,row,details,details,confirm,confirm,confirm]
        with patch.object(b,'shot',side_effect=frames),patch.object(b,'settle') as settle:
            b.buy_one(2,1)
        self.assertEqual(b.taps,[(1,500,166),(1,697,465),(1,545,450)])
        settle.assert_called_once_with(2,1,5)

    def test_new_size_requires_two_fresh_matching_details_frames(self):
        b=self.b
        frames=[buyer_image('purchase',2) for _ in range(4)]
        for frame,size in zip(frames,(3,5,3,3)):
            frame.info['size']=size
        def mismatch(frame,stage,kind,qty):
            self.assertEqual((stage,kind),('purchase',2))
            return '' if frame.info['size']==qty else 'qty'
        with patch.object(b,'shot',side_effect=frames) as shot,patch('buyer.mismatch',side_effect=mismatch):
            self.assertEqual(b.wait_details(2,(3,5)),3)
        self.assertEqual(shot.call_count,4)
        self.assertFalse(b.taps)

    def test_ambiguous_quantity_never_advances_to_confirmation(self):
        b=self.b
        b.frame=buyer_image('purchase',2)
        with patch('buyer.mismatch',return_value=''),self.assertRaises(Halt):
            b.wait_details(2,(3,5))
        self.assertFalse(b.taps)

    def test_visible_market_row_is_not_a_late_reward(self):
        b=self.b
        b.frame=buyer_image('listing',2)
        b.receipts[2,1]=5
        with patch('seller.reward',return_value=True),patch('seller.listing_open',return_value=True):
            b.wait_offer(2,(5,))
        self.assertFalse(b.taps)

    def test_late_overlay_dismissed_once_before_reading_new_price(self):
        b=self.b
        row=buyer_image('listing',2)
        overlay=Image.new('RGB',row.size)
        b.receipts[2,1]=5
        with patch.object(b,'shot',side_effect=[overlay,overlay,row,row]), \
             patch('seller.reward',side_effect=lambda im:im is overlay), \
             patch('seller.listing_open',side_effect=lambda im:im is row):
            b.wait_offer(2,(5,))
        self.assertEqual(b.taps,[(1,480,514)])

    def test_loading_above_correct_price_does_not_count_as_a_ready_row(self):
        b=self.b
        full=buyer_image('listing',2)
        for scale,row in ((1,full.resize((960,540),Image.Resampling.BOX)),(2,full)):
            with self.subTest(size=row.size):
                loading=row.copy()
                def white(rect):
                    loading.paste('white',tuple(scale*v for v in rect))
                white((470,240,490,265))
                self.assertFalse(seller.loading(loading))
                white((439,290,521,296))
                self.assertTrue(seller.loading(loading))
                with patch.object(b,'shot',side_effect=[loading,loading,row,row]) as shot:
                    b.wait_offer(2,(5,))
                self.assertEqual(shot.call_count,4)
        self.assertFalse(seller.loading(Image.new('RGB',(960,540),'white')))
        self.assertFalse(b.taps)

    def test_no_refresh_before_receipt_or_when_row_already_gone(self):
        b=self.b
        b.open_rows={2:(4,2)}
        b.frame=panel((4,2))
        b.reconcile()
        b.frame=panel((4,))
        b.reconcile(paid=2)
        self.assertFalse(b.taps)
        self.assertEqual(b.open_rows,{2:(4,)})

    def test_stale_seller_refreshes_only_relevant_verified_rows(self):
        b=self.b
        b.open_rows={2:(4,2),3:(4,)}
        stale,changed=panel((4,2)),panel((4,))
        def shot(n):
            if n==3 or b.elapsed>=.45:return changed
            return stale
        with patch.object(b,'shot',side_effect=shot):
            b.reconcile(paid=2)
        self.assertEqual(b.taps,[(2,445,512)])
        self.assertEqual(b.open_rows,{2:(4,),3:(4,)})
        self.assertGreaterEqual(b.elapsed,.55)
        self.assertLess(b.elapsed,1)

    def test_incomplete_frame_blocks_refresh(self):
        b=self.b
        b.open_rows={2:(4,2),3:(4,)}
        stale,changed=panel((4,2)),panel((4,))
        unknown=Image.new('RGB',(960,540))
        def shot(n):
            if b.elapsed<.21:return stale if n==2 else unknown
            return changed
        with patch.object(b,'shot',side_effect=shot):
            b.reconcile(paid=2)
        self.assertFalse(b.taps)
        self.assertEqual(b.open_rows,{2:(4,),3:(4,)})

    def test_one_round_waits_for_seller_after_refresh(self):
        b=self.b
        before,after=panel((2,)),panel(())
        with patch.object(b,'shot',side_effect=lambda n:before if b.elapsed<.35 else after):
            self.assertEqual(b.seller_progress(2,{2},1),set())
        self.assertEqual(b.taps,[(2,445,512)])
        self.assertGreaterEqual(b.elapsed,.35)
        self.assertLess(b.elapsed,.8)

if __name__=='__main__':
    unittest.main()
