"""No device access. Simulate the UI clock, market, and delayed receipts."""
from contextlib import ExitStack,redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import io,json,sys,unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_portable import buyer_image, seller_image
from test_timed_seller import panel
from desktop_worker import parse, Progress
from timed import TimedSession
from flow import Halt
import seller


class ClockSession(TimedSession):
    def __init__(self,folder):
        super().__init__({},lambda line:None,live=True,folder=folder,gap=44)
        self.elapsed=0
        self.taps=[]
        self.frame=None
    def shot(self,n):
        self.check()
        return self.frame
    def pause(self,seconds):
        self.check()
        self.elapsed+=max(seconds,0)
        if self.elapsed>300: raise AssertionError('simulation exceeded deadline')
    def tap(self,n,x,y,delay=.23):
        self.check()
        self.taps.append((n,x,y))
        self.pause(delay)


class TimedControlTests(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.root=Path(self.stack.enter_context(TemporaryDirectory()))
        self.bot=b=ClockSession(self.root)
        self.stack.enter_context(patch('time.monotonic',side_effect=lambda:b.elapsed))

    def test_scheduled_flag_and_progress_return_to_buyer(self):
        args=['--worker','trade','--gap','44','--scheduled','--serial','index:1',
              '--stop-file',str(self.root/'scratch/trade_stop_45_123.flag')]
        self.assertTrue(parse(self.root,args).scheduled)
        args.remove('--scheduled')
        self.assertFalse(parse(self.root,args).scheduled)
        with redirect_stdout(io.StringIO()):
            p=Progress(self.root,44,{2:2},True)
            for k in (2,3):
                p(dict(event='preparing',kind=k))
                p(dict(event='listed',kind=k))
                p(dict(event='waiting',kind=k,confirmed_at_epoch=44*k,expected_visible_at_epoch=44*k+60))
            p(dict(event='buying',kind=2))
            p(dict(event='paid',kind=2,ordinal=1))
        snapshot=json.loads(p.path.read_text(encoding='utf8'))
        self.assertEqual((snapshot['flow_mode'],snapshot['item_type'],snapshot['purchased_listing_count']),
                         ('fast_three_type',2,1))

    def test_exact_image_never_refreshes(self):
        b=self.bot
        b.frame=buyer_image('listing',2)
        with patch('flow.read_gold',return_value=150778):
            b.wait_offer(2,150778)
        self.assertFalse(b.taps)

    def test_search_rechecks_the_result_not_the_text_field(self):
        b=self.bot
        typed=[]
        b.d[1]=type('Input',(),{'text':lambda self,v:typed.append(v)})()
        old,target=buyer_image('search',3),buyer_image('search',4)
        with patch('seller.buy_tab',return_value=True),patch.object(b,'shot',side_effect=lambda n:
                target if b.taps.count((1,867,75))==2 else old):
            self.assertIs(b.search(4),target)
        self.assertEqual(typed,[seller.NAMES[4]])
        self.assertEqual(b.taps,[(1,675,75),(1,867,75),(1,867,75)])

    def test_search_stops_if_the_old_table_stays_visible(self):
        b=self.bot
        b.d[1]=type('Input',(),{'text':lambda self,v:None})()
        b.frame=buyer_image('search',3)
        with patch('seller.buy_tab',return_value=True),self.assertRaises(Halt):
            b.search(4)
        self.assertEqual(b.taps,[(1,675,75)]+[(1,867,75)]*3)
        self.assertFalse(b.sent)

    def test_bad_unit_price_after_five_orders(self):
        b=self.bot
        b.start=180778
        b.budget=45000
        b.confirmed={(2,n) for n in range(2,11)}
        b.receipts={(2,n) for n in range(1,6)}
        b.frame=buyer_image('listing',2)
        b.frame.paste('red',(1390,310,1420,354))
        with patch('flow.read_gold',return_value=155778),patch('seller.listing_open',return_value=True):
            with self.assertRaisesRegex(Halt,'unit'): b.buy_one(2,6)
        self.assertEqual(b.taps,[(1,870,512)]*2)
        self.assertEqual(len(b.receipts),5)
        self.assertFalse(b.sent)

    def test_missing_receipt_blocks_next_purchase(self):
        b=self.bot
        b.frame=buyer_image('listing',2)
        with patch('flow.read_gold',return_value=150778):
            with self.assertRaises(Halt): b.wait_offer(2,155778)
        self.assertFalse(b.taps)

    def test_delayed_reward_debit_counted_once(self):
        b=self.bot
        b.frame=buyer_image('listing',2)
        with patch('seller.reward',side_effect=[True,True,False,False,False,False]), \
             patch('seller.listing_open',return_value=True), \
             patch('flow.read_gold',side_effect=[None,155778,150778,150778]):
            b.settle(2,6,155778)
        self.assertEqual(b.receipts,{(2,6)})
        self.assertEqual(b.taps,[(1,500,166)])

    def test_single_final_tap_even_when_listing_lags(self):
        b=self.bot
        b.open_rows={2:(2,)}
        preview=seller_image('sell3')
        old,new=panel((2,)),panel((3,2))
        with patch.object(b,'shot',side_effect=[preview,preview,old,old,old,new,new]):
            b.list_one(2,3)
        self.assertEqual(b.taps,[(2,545,450)])
        self.assertEqual(b.confirmed,{(3,2)})
        b.frame=preview
        with self.assertRaises(Halt): b.list_one(2,3)
        self.assertEqual(b.taps,[(2,545,450)])

    def test_toast_does_not_trigger_repeated_editor_open(self):
        b=self.bot
        b.stock={2:1}
        b.open_rows={2:(3,)}
        hidden,clear=panel((3,)),panel((3,),stock=1)
        preview=seller_image('sell4')
        def shot(n):
            if not b.taps: return hidden if b.elapsed<1 else clear
            return preview
        with patch.object(b,'shot',side_effect=shot),patch('seller.editor',return_value=True):
            self.assertEqual(b.prepare(2),4)
        self.assertEqual(b.taps.count((2,587,135)),1)
        self.assertEqual(b.taps.count((2,804,468)),1)
        self.assertNotIn((2,545,450),b.taps)

    def test_older_row_disappears_under_newer_rows(self):
        b=self.bot
        b.open_rows={2:(4,3,2)}
        b.frame=panel((4,3))
        b.reconcile(2)
        self.assertEqual(b.open_rows,{2:(4,3)})
        b.frame=panel((3,))
        with self.assertRaises(Halt): b.reconcile(3)

    def test_two_sellers_missing_against_one_debit(self):
        b=self.bot
        b.open_rows={2:(4,3,2),3:(4,3,2)}
        b.frame=panel((4,3))
        with self.assertRaises(Halt): b.reconcile(2)
        self.assertFalse(b.taps)


if __name__=='__main__':
    unittest.main()
