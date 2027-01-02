"""Exercise the status stream and fail-closed launch checks without game I/O."""
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import io, json, sys, threading, unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import devices
from desktop_worker import Progress, Halt, validate, parse, monitor

class DesktopTests(unittest.TestCase):
    def test_device_name_aliases(self):
        rows = [dict(index=i, name=name, is_process_started=True, is_android_started=True)
                for i, name in enumerate(['ghostm 1', 'ghost m-3', 'ghostm 10', 'ghostm 11'])]
        self.assertEqual(list(devices._targets(rows)), [1, 3, 10])
        with self.assertRaises(ValueError):
            devices._targets(rows + [dict(rows[0], index=7, name='ghost m-1')])

    def test_mumu_without_global_or_version_suffix(self):
        root = Path('C:/Program Files/Netease/MuMuPlayer')
        manager = root / 'nx_main/MuMuManager.exe'
        sdk = root / 'nx_main/sdk/external_renderer_ipc.dll'
        rows = {'7': dict(index='7', name='ghost m-1',
                          is_process_started=True, is_android_started=True)}
        with patch.object(Path, 'is_file', lambda p: p in (manager, sdk)), \
             patch.object(Path, 'resolve', lambda p, strict=False: p), \
             patch.object(devices.subprocess, 'run') as run:
            run.return_value.stdout = json.dumps(rows).encode()
            found = devices.discover()
        self.assertEqual(run.call_args.args[0], [str(manager), 'info', '-v', 'all'])
        self.assertEqual({n: d.index for n, d in found.items()}, {1: 7})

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
    def test_buyer_is_screen_one_even_if_selection_is_reversed(self):
        d={n:SimpleNamespace(index=n) for n in range(1,11)}
        ids=[f'index:{n}' for n in d]
        self.assertEqual(validate(d,ids),d)
        self.assertEqual(list(validate(d,ids[::-1])),list(d))
        with self.assertRaisesRegex(Halt,'จอ 1'):validate(d,ids[1:])
        with self.assertRaisesRegex(Halt,'จอขาย'):validate(d,ids[:1])
        d.pop(10)
        with self.assertRaises(Halt):validate(d,ids)
        self.assertEqual(validate(d,ids[:-1]),d)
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
