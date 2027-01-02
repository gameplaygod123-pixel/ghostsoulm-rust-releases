"""Exercise the desktop selection boundary without a MuMu connection."""
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch, Mock
import io
import json
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_timed_flow import ClockSession, Halt, panel, seller_image
from test_variable_stacks import inventory
import desktop_worker as worker


class SelectedScreensTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        (self.root/'scratch').mkdir()
        self.devices={n:SimpleNamespace(index=80-n, capture=Mock(), tap=Mock(),
                                        text=Mock(), close=Mock()) for n in (1,2,3,5,9,10)}
        self.devices[1].capture.return_value=seller_image('buy')
        self.devices[5].capture.return_value=panel((),1)
        self.devices[9].capture.return_value=inventory(4,4)
        self.devices[10].capture.return_value=panel(())

    def launch(self,nums,scheduled=False):
        args=['--worker','trade','--gap','44','--stop-file',
              str(self.root/'scratch/trade_stop_123_456.flag')]
        if scheduled:
            args.append('--scheduled')
        for n in nums:
            args.extend(['--serial',f'index:{80-n}'])
        with patch.object(worker,'__file__',str(self.root/'bundle/once/desktop_worker.py')), \
             patch.object(worker,'discover',return_value=self.devices), \
             redirect_stdout(io.StringIO()) as log:
            worker.run(self.root,args,dry=True)
            return log.getvalue()

    def test_nonconsecutive_selection_uses_actual_mumu_indices_and_selected_stock(self):
        for scheduled in (False,True):
            with self.subTest(scheduled=scheduled):
                log=self.launch([9,1,5,10],scheduled)
                self.assertIn('จอขายที่เลือก 5, 9, 10',log)
                self.assertIn('3 กอง • 13 กล่อง • วงเงิน 13,000',log)
                self.assertIn('จอ 9 4/4',log)
                for n,d in self.devices.items():
                    self.assertEqual(d.capture.called,n in (1,5,9,10))
                    self.assertEqual(d.close.called,n in (1,5,9,10))
                    d.tap.assert_not_called()
                    d.text.assert_not_called()
        for file in (self.root/'scratch/sale_history').glob('*/events.jsonl'):
            scan=json.loads(file.read_text(encoding='utf8'))
            self.assertEqual(scan['stock'],{'5':[5],'9':[4,4],'10':[]})
            self.assertEqual(scan['budget'],13000)

    def test_only_two_open_screens_required(self):
        self.devices={n:self.devices[n] for n in (1,5)}
        self.assertIn('1 กอง • 5 กล่อง',self.launch([1,5],True))

    def test_invalid_selection_never_reaches_any_device(self):
        for nums,reason in [([3,5],'จอ 1'),([1],'จอขาย'),([1,5,5],'ซ้ำ'),([1,5,6],'ไม่พบ')]:
            with self.subTest(nums=nums),self.assertRaisesRegex(Halt,reason):
                self.launch(nums)
        for d in self.devices.values():
            d.capture.assert_not_called()
            d.tap.assert_not_called()
            d.text.assert_not_called()
        self.assertFalse((self.root/'scratch/sale_history').exists())

    def test_unselected_seller_cannot_join_an_active_batch(self):
        b=ClockSession(self.root)
        b.d=worker.validate(self.devices,['index:79','index:75'])
        b.frame=seller_image('sell2')
        with self.assertRaises(Halt):
            b.list_group([5,9],2)
        self.assertFalse(b.sent)
        self.assertFalse(b.taps)

    def test_scan_itself_requires_buyer_and_distinct_sellers(self):
        b=ClockSession(self.root)
        b.shot=Mock(side_effect=AssertionError('unexpected capture'))
        for d in ({5:self.devices[5]}, {1:self.devices[1]},
                  {1:self.devices[1],5:self.devices[1]}):
            b.d=d
            with self.assertRaises(Halt):
                b.scan()
        b.shot.assert_not_called()


if __name__=='__main__':
    unittest.main()
