"""Exercise the status stream and fail-closed launch checks without game I/O."""
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import io, json, sys, threading, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from desktop_worker import Progress, Halt, validate, parse, monitor

class DesktopTests(unittest.TestCase):
    def test_counters(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            p=Progress(tmp,44,{2:(3,),3:(6,)})
            p(dict(event='preparing',kind=2))
            for qty in (3,6): p(dict(event='listed',kind=2,quantity=qty))
            p(dict(event='waiting',kind=2,confirmed_at_epoch=100,expected_visible_at_epoch=160))
            p(dict(event='buying',kind=2))
            for i,qty in enumerate((6,3),1): p(dict(event='paid',kind=2,ordinal=i,quantity=qty))
            p(dict(event='settled',kind=2))
            p(dict(event='done'))
            lines=out.getvalue().splitlines()
            self.assertEqual(lines[-5].split('\t'),['TRADE_STATUS','completed','2','9','2','2','160'])
            self.assertEqual(lines[-3].split('\t'),['TRADE_ROW','2','purchased','100','160','9','2','2'])
            snap=json.loads(p.path.read_text(encoding='utf8'))
            self.assertEqual(snap['purchased_listing_count'],2)
            self.assertEqual(snap['quantity'],9)
            self.assertEqual(snap['fast_schedule'][3]['status'],'skipped')
    def test_wrong_buyer_or_missing_screen(self):
        d={n:SimpleNamespace(index=n) for n in range(1,11)}
        ids=[f'index:{n}' for n in d]
        validate(d,ids)
        with self.assertRaises(Halt):validate(d,ids[::-1])
        d.pop(10)
        with self.assertRaises(Halt):validate(d,ids)
    def test_stop(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/'scratch'
            folder.mkdir()
            flag=folder/'trade_stop_456_123.flag'
            args=['--worker','trade','--gap','44','--serial','index:1','--stop-file']
            opts=parse(root,args+[str(flag)])
            with self.assertRaises(Halt):parse(root,args+[str(root/flag.name)])
            stop=threading.Event()
            opts.stop_file.touch()
            worker=threading.Thread(target=monitor,args=(flag,stop),daemon=True)
            worker.start()
            self.assertTrue(stop.wait(2))
            worker.join(1)
if __name__=='__main__':
    unittest.main()
