"""Regression tests for the 9-seller queue. No transport or game input."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_timed_flow import ClockSession, Halt, panel
from test_portable import seller_image
from timed import TimedSession


class SchedulingTests(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.folder=Path(stack.enter_context(TemporaryDirectory()))
        self.bot=b=ClockSession(self.folder)
        self.clock=stack.enter_context(patch('time.monotonic',side_effect=lambda:b.elapsed))

    def test_44s_interval_never_preempts_nine_purchases(self):
        b=self.bot
        plan={n:(3,5,6) for n in range(2,11)}
        b.scan=lambda:plan
        b.prepare=lambda n:5-b.stock[n]
        b.search=lambda k:None
        b.check_market=lambda:None
        b.reconcile=lambda:None
        events=[]
        def post(ids,k):
            self.assertEqual(list(ids),list(range(2,11)))
            self.assertFalse(b.current)
            # Include simulated registration lag in the 60-second timer.
            start=b.elapsed
            events.append(('sell',k,start))
            for n in ids:
                b.lots[k,n]=b.remaining[n][0]
                b.remaining[n]=b.remaining[n][1:]
                b.confirmed.add((k,n))
            b.pause(1)
            return start
        def receive():
            k,left,ready=b.queue[0]
            self.assertGreaterEqual(b.elapsed,ready)
            b.current=k
            events.append(('buy',k,b.elapsed))
            b.pause(5.24 if left%2 else 7.23)
            b.receipts[k,left]=b.lots[k,left+1]
            if left>1:
                b.queue[0][1]-=1
            else:
                b.current=None
                b.queue.popleft()
                for n,rows in b.open_rows.items():
                    b.open_rows[n]=tuple(v for v in rows if v!=k)
        b.list_group=post
        b.receive=receive
        self.assertEqual(b.run(plan),27)
        self.assertEqual(b.received_items,9*(3+5+6))
        self.assertEqual(b.budget,b.received_items*1000)
        self.assertFalse(any(b.remaining.values()))
        sales=[t for event,k,t in events if event=='sell']
        self.assertEqual(len(sales),3)
        self.assertTrue(all(t-s>=44 for s,t in zip(sales,sales[1:])))
        self.assertEqual([(e,k) for e,k,t in events],
                         [('sell',2),('sell',3)]+[('buy',2)]*9+
                         [('sell',4)]+[('buy',3)]*9+[('buy',4)]*9)
        for k in range(2,5):
            indices=[i for i,(e,t,_) in enumerate(events) if (e,t)==('buy',k)]
            self.assertEqual(indices,list(range(indices[0],indices[0]+9)))
            self.assertGreaterEqual(events[indices[0]][2],sales[k-2]+61)

    def test_refresh_again_only_if_still_stale(self):
        b=self.bot
        b.open_rows={2:(3,2),3:(3,)}
        old,changed=panel((3,2)),panel((3,))
        def shot(n):
            return old if n==2 and len(b.taps)<2 else changed
        b.shot=shot
        b.reconcile(paid=2)
        self.assertEqual(b.taps,[(2,445,512)]*2)
        self.assertGreaterEqual(b.elapsed,1.35)
        self.assertLess(b.elapsed,2)
        self.assertEqual(b.open_rows,{2:(3,),3:(3,)})

    def test_stale_timeout_stops_without_buying_again(self):
        b=self.bot
        b.open_rows={2:(2,)}
        b.frame=panel((2,))
        with self.assertRaises(Halt):
            b.reconcile(paid=2)
        self.assertEqual(b.taps,[(2,445,512)]*3)
        self.assertEqual(b.open_rows,{2:(2,)})
        self.assertFalse(b.sent)

    def test_final_mismatch_on_screen_ten_blocks_the_whole_group(self):
        b=self.bot
        calls={n:0 for n in range(2,11)}
        good,bad=seller_image('sell2'),seller_image('sell3')
        def shot(n):
            calls[n]+=1
            return bad if n==10 and calls[n]==2 else good
        b.shot=shot
        with self.assertRaisesRegex(Halt,'10'):
            b.list_group(range(2,11),2)
        self.assertFalse(b.sent)
        self.assertFalse(b.taps)


class DispatchTests(unittest.TestCase):
    def test_all_nine_submit_before_waiting_for_any_receipt(self):
        with TemporaryDirectory() as folder:
            b=TimedSession(dict.fromkeys(range(1,11)),gap=44,live=True,folder=Path(folder))
            b.open_rows={n:() for n in range(2,11)}
            b.remaining={n:(5,) for n in b.open_rows}
            b.lots={(2,n):5 for n in b.open_rows}
            before=seller_image('sell2')
            after=panel((2,))
            submitted={}
            ready=Barrier(9,timeout=5)
            def tap(n,x,y,delay):
                self.assertEqual((x,y),(545,450))
                self.assertNotIn(n,submitted)
                submitted[n]=True
                ready.wait()
            b.tap=tap
            b.shot=lambda n:after.copy() if n in submitted else before.copy()
            b.pause=lambda delay:b.check()
            b.list_group(range(2,11),2)
            self.assertEqual(set(submitted),set(range(2,11)))
            self.assertEqual(b.confirmed,{(2,n) for n in range(2,11)})
            self.assertFalse(any(b.remaining.values()))
            with self.assertRaises(Halt):
                b.list_group(range(2,11),2)


if __name__=='__main__':
    unittest.main()
