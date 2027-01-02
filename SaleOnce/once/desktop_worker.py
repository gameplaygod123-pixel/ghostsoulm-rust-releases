"""Adapter for the original desktop's --worker trade command and trade_state.json."""
from pathlib import Path
import argparse, contextlib, os, signal, sys, json, re, threading, time, msvcrt, ctypes
from devices import discover
from seller import NAMES, PRICE
from flow import Session, Halt, selected_sellers
from timed import TimedSession

class Progress:
    def __init__(self,home,gap,stock,scheduled=False):
        self.mode='fast_three_type' if scheduled else 'full'
        self.folder=Path(home)/'scratch/gem_box_flow'
        self.folder.mkdir(parents=True,exist_ok=True)
        self.path=self.folder/'trade_state.json'
        self.lock=threading.Lock()
        self.rows={}
        self.planned=sum(map(len,stock.values()))
        for k,title in {1:'[Artisan] หีบอัญมณีเครื่องประดับ',**NAMES}.items():
            self.rows[k]=dict(item_type=k,item_name=title,status='skipped' if k==1 else 'pending',
                scheduled_confirm_at_epoch=None,confirmed_at_epoch=None,expected_visible_at_epoch=None,
                expected_listing_count=0,quantity=0,purchased_listing_count=0)
        self.active=2
        self.gap=gap
        self.status='scanning_inventory'
        self.write()
    def write(self):
        row=self.rows[self.active]
        data=dict(row,status=self.status,flow_mode=self.mode,market_delay_seconds=60,
                  fast_sell_gap_seconds=self.gap,fast_schedule=list(self.rows.values()))
        tmp=self.path.with_suffix(f'.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
        for i in range(6):
            try:
                os.replace(tmp,self.path)
                break
            except PermissionError:
                if i==5: raise
                time.sleep(.04)
        # The desktop receives live table updates on stdout. JSON is the snapshot.
        def counts(r):
            return r['quantity'],r['purchased_listing_count'],r['expected_listing_count']
        print('TRADE_STATUS',self.status,self.active,*counts(row),
              row['expected_visible_at_epoch'] or 0,sep='\t',flush=True)
        for r in self.rows.values():
            print('TRADE_ROW',r['item_type'],r['status'],r['scheduled_confirm_at_epoch'] or 0,
                  r['expected_visible_at_epoch'] or 0,*counts(r),sep='\t',flush=True)
    def __call__(self,event):
        with self.lock:
            kind=event.get('kind',self.active)
            row=self.rows[kind]
            tag=event['event']
            if tag=='preparing':
                self.active=kind
                self.status='scanning_inventory'
                row['status']='preparing'
            elif tag=='listed':
                row['expected_listing_count']+=1
                row['quantity']+=event['quantity']
            elif tag=='waiting':
                self.status='waiting_for_market'
                row.update(status='waiting_market',confirmed_at_epoch=event['confirmed_at_epoch'],
                    scheduled_confirm_at_epoch=event['confirmed_at_epoch'],
                    expected_visible_at_epoch=event['expected_visible_at_epoch'])
            elif tag=='buying':
                self.active=kind
                row['status']=self.status='buying'
            elif tag=='paid':
                row['purchased_listing_count']=event['ordinal']
            elif tag=='settled':
                row['status']='purchased'
                self.status='purchased'
            elif tag=='done':
                self.status='completed'
                for entry in self.rows.values():
                    if entry['status']=='pending':entry['status']='skipped'
            elif tag=='error':
                self.status='error'
                if row['status']!='purchased':row['status']='error'
            else:return
            self.write()

def parse(home,args):
    p=argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument('--worker',choices=['trade'],required=True)
    p.add_argument('--gap',type=int,required=True)
    p.add_argument('--scheduled',action='store_true')
    p.add_argument('--serial',action='append',required=True)
    p.add_argument('--stop-file',type=Path,required=True)
    a=p.parse_args(args)
    stopfile=a.stop_file.resolve()
    if stopfile.parent!=(home/'scratch').resolve() or not re.fullmatch('trade_stop_[0-9]+_[0-9]+[.]flag',stopfile.name):
        raise Halt('ไม่พบไฟล์ควบคุมหยุดงานของหน้าหลัก')
    if not 1<=a.gap<=300: raise Halt('ช่วงเวลาอยู่นอกขอบเขต')
    return a

def validate(devices,serials):
    # The desktop sends MuMu indices. They can differ from the number in
    # ghost m-N. Never fill holes with unselected devices or change buyers.
    lookup={f'index:{device.index}':n for n,device in devices.items()}
    if len(lookup)!=len(devices) or len(serials)!=len(set(serials)):
        raise Halt('พบจอซ้ำ กรุณาค้นหาจอใหม่แล้วเลือกอีกครั้ง')
    if 1 not in devices or f'index:{devices[1].index}' not in serials:
        raise Halt('กรุณาเปิดและเลือกจอ 1 (ghost m-1) เป็นผู้ซื้อคืนก่อนเริ่ม')
    if any(serial not in lookup for serial in serials):
        raise Halt('ไม่พบจอขายที่เลือกบางจอ กรุณาเปิดจอที่เลือกแล้วค้นหาจอใหม่')
    selected={lookup[serial]:devices[lookup[serial]] for serial in serials}
    sellers=selected_sellers(selected)
    return {n:selected[n] for n in [1,*sellers]}

@contextlib.contextmanager
def exclusive(home):
    with (home/'scratch/sale-once.lock').open('a+b') as f:
        f.seek(0)
        try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as ex:raise Halt('มีงานขายกำลังทำอยู่') from ex
        try:yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)

def monitor(flag,stop):
    while not stop.wait(.12):
        if flag.exists():
            stop.set()
            return

def emit(msg):
    print('[ขายกล่องมะณี] '+str(msg),flush=True)

def run(home,args,*,dry=False):
    opts=parse(home,args)
    if opts.stop_file.exists(): raise Halt('หยุดงานแล้ว')
    if Path(__file__).resolve().parents[2]!=home.resolve():
        raise Halt('ตำแหน่งโฟลเดอร์โปรแกรมไม่ถูกต้อง')
    stop=threading.Event()
    progress=None
    session=None
    devices={}
    with exclusive(home):
        watcher=threading.Thread(target=monitor,args=(opts.stop_file,stop),daemon=True)
        watcher.start()
        try:
            devices=validate(discover(),opts.serial)
            options=dict(live=not dry,stop=stop,folder=home/'scratch/sale_history')
            if opts.scheduled:
                session=TimedSession(devices,emit,gap=opts.gap,**options)
                emit(f'ขายตามเวลา • เว้นอย่างน้อย {opts.gap} วินาที')
            else:
                session=Session(devices,emit,**options)
            plan=session.scan()
            total=sum(map(len,plan.values()))
            boxes=sum(map(sum,plan.values()))
            selected=', '.join(map(str,plan))
            emit(f'จอ 1 ซื้อคืน • จอขายที่เลือก {selected} • {total} กอง • {boxes} กล่อง • วงเงิน {boxes*PRICE:,} ทอง')
            emit('จำนวนกล่องรายกอง • '+' • '.join(f'จอ {n} '+ '/'.join(map(str,qs)) for n,qs in plan.items() if qs))
            if dry:
                emit('ตรวจจออย่างเดียว • ไม่ส่งคำสั่งสัมผัสหรือซื้อขาย')
                return
            if total==0: raise Halt('ไม่พบกองหีบชนิดที่รองรับ')
            emit(f'ซื้อเร็ว • ตรวจราคาชิ้นละ {PRICE:,} ทอง ข้ามราคารวมและยอดทอง • ตรวจป๊อปอัปรับของทุกกอง ตรวจจอขายตอนจบชุด • อาจซื้อของผู้ขายอื่นที่ตั้งราคาเท่ากัน')
            progress=Progress(home,opts.gap,plan,opts.scheduled)
            count=session.run(plan,on_event=progress)
            if session.skipped:
                skipped=[q for stacks in session.skipped.values() for q in stacks]
                emit(f'เว้นหีบนอกกลุ่มที่รองรับ {len(skipped)} กอง รวม {sum(skipped)} กล่องไว้ในกระเป๋า')
            emit(f'เสร็จครบ {count} กอง รวม {session.received_items} กล่อง • ตรวจรายการขายแล้ว')
        except Exception as e:
            if progress:progress({'event':'error'})
            if session:
                session.record('stopped',reason=str(e))
                emit(f'ตรวจพบรายการหลังลงขายแล้ว {len(session.confirmed)} กอง รับของแล้ว {len(session.receipts)} กอง')
                pending=sorted({key[1] for key in session.sent-session.confirmed if key[0] in NAMES})
                if pending:
                    emit('ยังตรวจผลขายไม่ได้ • จอ '+', '.join(map(str,pending))+' • ของอาจลงตลาดแล้ว')
                if session.sent:emit('ตรวจรายการค้างและของที่ได้รับก่อนเริ่มใหม่ ระบบไม่กดยืนยันซ้ำหรือยกเลิกของในตลาดเอง')
            raise
        finally:
            stop.set()
            watcher.join(1)
            for device in devices.values(): device.close()

if __name__=='__main__':
    try:run(Path.cwd(),sys.argv[1:])
    except Exception as exc:
        emit('หยุด • '+str(exc))
        sys.exit(1)

