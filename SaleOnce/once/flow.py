"""One batch at a time. Only a fresh, explicitly enabled session may confirm trades."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import json
import logging
import os
import threading
import time
import buyer
import seller as s

# Poll transitions quickly, but keep two matching samples one 15 fps frame apart.
BUY_POLL = .04
BUY_STABLE = .067
SELL_POLL = .10
MAX_SELLERS = 9
# Re-read between attempts. Keep a late third chance if the game throttles
# the first two refreshes. Never touch the buy button while reconciling.
SELL_REFRESH_DELAYS = (1.35, 1.65, float('inf'))

class Halt(RuntimeError):
    pass

def selected_sellers(devices):
    """Keep the real ghost m-N numbers, even for nonconsecutive selections."""
    if 1 not in devices:
        raise Halt('กรุณาเลือกจอ 1 (ghost m-1) เป็นผู้ซื้อคืนก่อนเริ่ม')
    if len(devices)<2:
        raise Halt('กรุณาเลือกจอขายเพิ่มอย่างน้อย 1 จอ จากจอ 2–10')
    if (any(type(n) is not int or n not in range(1,11) for n in devices)
            or len({d.index for d in devices.values()})!=len(devices)):
        raise Halt('หมายเลขจอไม่ถูกต้องหรือซ้ำกัน กรุณาค้นหาจอใหม่')
    return sorted(n for n in devices if n!=1)

class Session:
    def __init__(self, devices, emit=print, *, live=False, stop=None, folder=None):
        self.d = devices
        self.emit = emit
        self._on_event = None
        self.live = live
        self.stop = stop if stop is not None else threading.Event()
        self.lock = threading.Lock()
        self.log = (folder or Path(__file__).resolve().parent/'history') / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.log.mkdir(parents=True,exist_ok=False)
        self.sent = set()
        self.receipts = {}   # (kind, purchase ordinal) -> received quantity
        self.remaining = {}  # screen -> inventory sizes, in slot order
        self.lots = {}       # sale key -> quantity proven by preview
        self.confirmed = set()
        self.cleared = set() # matched receipt sizes AND disappeared from seller
        self.latest = {}     # (kind, screen) -> current sale key
        self.skipped = {}    # untouched prefix of unsupported chest stacks
        self.budget = 0
        self._paid_row = None

    def record(self,event,**kwargs):
        entry = dict(time=datetime.now().isoformat(timespec='milliseconds'),event=event,**kwargs)
        with self.lock:
            with (self.log/'events.jsonl').open('a',encoding='utf-8') as f:
                f.write(json.dumps(entry,ensure_ascii=False)+'\n')
                f.flush()
                os.fsync(f.fileno())
        # Worker threads can report progress. Never hand out live stock or
        # seller lists, or call UI code while holding the transaction lock.
        callback = self._on_event
        if callback is not None:
            try:
                callback(deepcopy(entry))
            except Exception:
                logging.getLogger(__name__).exception('Progress callback failed for %s', event)

    def check(self):
        if self.stop.is_set():
            raise Halt('หยุดตามคำสั่ง ตรวจรายการค้างก่อนเริ่มใหม่')

    def pause(self,seconds):
        if self.stop.wait(max(0,seconds)):
            self.check()

    def shot(self,n):
        self.check()
        return self.d[n].capture()

    def tap(self,n,x,y,delay=.23):
        self.check()
        self.d[n].tap(x,y)
        self.pause(delay)

    def wait(self,n,predicate,description,timeout=12,stable=1,*,read=None):
        capture=read or self.shot
        deadline=time.monotonic()+timeout
        matches=0
        while True:
            im=capture(n)
            matches=matches+1 if predicate(im) else 0
            if matches>=stable:
                return im
            if time.monotonic()>=deadline:
                im.save(self.log/f'check-{n}-{time.time_ns()}.png')
                raise Halt(f'จอ {n} รอ{description}เกิน {timeout} วินาที')
            delay=BUY_STABLE if matches else BUY_POLL
            self.pause(delay if n==1 else .23)

    def parallel(self,ids,fn):
        ids=sorted(ids)
        if not ids:
            return {}
        first_error=[]
        def guarded(n):
            try:
                self.check()
                return fn(n)
            except Exception as exc:
                with self.lock:
                    if not first_error:
                        first_error.append(exc)
                    self.stop.set()
                raise
        # Each emulator has its own SDK process and lock. A pool smaller than
        # the group leaves sellers queued behind other sellers' receipt waits.
        with ThreadPoolExecutor(max_workers=min(MAX_SELLERS,len(ids))) as pool:
            pending={pool.submit(guarded,n):n for n in ids}
            result={}
            for job in as_completed(pending):
                if job.exception() is not None:
                    for other in pending:
                        other.cancel()
                    raise first_error[0]
                result[pending[job]]=job.result()
        return {n:result[n] for n in ids}

    def seller_panel(self,n):
        """Read a seller tab only when no editor or confirmation is expected."""
        im=self.shot(n)
        if not self.live or n not in range(2,11) or not s.unpriced_editor(im):
            return im
        for attempt in (1,2):
            # If a transition, confirmation or entered price replaced the
            # empty editor, leave the new screen entirely to the caller.
            self.pause(SELL_POLL)
            im=self.shot(n)
            if not s.unpriced_editor(im):
                return im
            self.tap(n,867,41,.25)
            self.record('seller_editor_close',screen=n,attempt=attempt)
            self.emit(f'จอ {n} • พบหน้าลงทะเบียนสินค้าราคา 0 • กดปิดครั้งที่ {attempt} แล้วตรวจรายการขายใหม่')
            deadline=time.monotonic()+1.8
            stable=0
            while True:
                im=self.shot(n)
                stable=stable+1 if s.sell_tab(s.frame(im)) else 0
                if stable>=2:
                    # Navigation alone proves nothing about any sale. The
                    # caller must still check the actual rows or inventory.
                    self.record('seller_panel_restored',screen=n,attempt=attempt)
                    return im
                if time.monotonic()>=deadline:
                    break
                self.pause(SELL_POLL)
            if not s.unpriced_editor(im):
                return im
        im.save(self.log/f'unresolved-{n}.png')
        raise Halt(f'จอ {n} ปิดหน้าลงทะเบียนสินค้าราคา 0 ไม่สำเร็จหลังลอง 2 ครั้ง')

    def scan(self):
        sellers=selected_sellers(self.d)
        def stock(n):
            try:
                return s.inventory_sizes(self.seller_panel(n))
            except ValueError as e:
                raise Halt(f'จอ {n} {e}') from e
        im = self.shot(1)
        if not s.buy_tab(im):
            raise Halt('ให้จอ 1 เปิดแท็บซื้อในตลาด')
        counts=self.parallel(sellers,stock)
        if not s.buy_tab(self.shot(1)):
            raise Halt('จอ 1 ออกจากแท็บซื้อระหว่างตรวจหีบ')
        self.record('scan',stock=counts,budget=sum(map(sum,counts.values()))*s.PRICE)
        return counts

    def start_plan(self,approved):
        sizes=self.scan()
        if sizes!=approved:
            raise Halt('จำนวนหีบรายกองเปลี่ยน กรุณาตรวจใหม่')
        self.remaining=dict(sizes)
        self.budget=sum(map(sum,sizes.values()))*s.PRICE
        return {n:len(stack) for n,stack in sizes.items()}

    def lot_key(self,k,n):
        # Preserve the original identifier for the first stack of each type.
        return self.latest.get((k,n),(k,n))

    def lot_size(self,k,n):
        return self.lots[self.lot_key(k,n)]

    def seller_rows(self,n,im):
        return s.listings(im,{k:self.lot_size(k,n) for k in s.NAMES if self.lot_key(k,n) in self.lots})

    @property
    def received_items(self):
        return sum(self.receipts.values())

    def outstanding(self,k):
        # The market can reorder equal kinds. Reserve each size only as
        # many times as that exact size has been successfully listed.
        counts=Counter(self.lots[key] for key in self.confirmed if key[0]==k)
        counts.subtract(q for (kind,_),q in self.receipts.items() if kind==k)
        if any(v<0 for v in counts.values()):
            raise Halt('จำนวนกล่องที่ซื้อไม่ตรงกับกองที่ลงขาย')
        return tuple(q for q,v in counts.items() if v>0)

    def check_cleared(self,k,screens):
        # Compare multisets: equal counts and equal sums alone are insufficient.
        sold={n:self.lot_size(k,n) for n in screens}
        bought=[qty for (kind,_),qty in self.receipts.items() if kind==k]
        if not sold or Counter(sold.values())!=Counter(bought[-len(sold):]):
            raise Halt('จำนวนกล่องรายกองฝั่งขายไม่ตรงกับที่รับ หยุดก่อนเริ่มชุดใหม่')
        self.record('batch_sizes',kind=k,quantities=sold,items=sum(sold.values()))
        self.cleared.update(self.lot_key(k,n) for n in sold)

    def check_market(self):
        self.wait(1,s.buy_tab,'แท็บซื้อก่อนลงขาย',5,2)

    def ready_stock(self,n,im):
        try:
            return bool(self.remaining[n]) and s.inventory_sizes(im)==self.skipped.get(n,())+self.remaining[n]
        except ValueError:
            return False

    def open_chest_editor(self,n):
        # Wait out the success toast before selecting the next eligible slot.
        previous=None
        def stable_form(im):
            nonlocal previous
            form='chest' if s.editor(im) else 'other' if s.unpriced_editor(im) else None
            stable=form is not None and form==previous
            previous=form
            return stable
        for attempt in (1,2):
            self.wait(n,lambda im:self.ready_stock(n,im),'ช่องหีบและจำนวนที่ถูกต้อง',9,2,
                      read=self.seller_panel)
            self.tap(n,*s.slot_center(len(self.skipped.get(n,()))),.42)
            previous=None
            self.wait(n,stable_form,'หน้าใส่ราคา',8)
            if previous=='chest':
                return
            # A different item opened. Recheck the panel and stock from
            # scratch before trying the same slot again. Never type here.
            self.seller_panel(n)
        raise Halt(f'จอ {n} เปิดช่องหีบไม่สำเร็จหลังลอง 2 ครั้ง')

    def open_sale_preview(self,n,qty):
        # This is the form's review button. The separate final listing
        # button is only pressed by _submit after the group barrier.
        if not self.live or n==1 or n not in self.d:
            raise Halt('เปิดป๊อปอัปได้เฉพาะจอขายที่เลือกในโหมดทำงานจริง')
        original=self.wait(n,s.editor,'แป้นตัวเลข')
        self.tap(n,804,468,.4)
        started=time.monotonic()
        deadline=started+10
        retry_at=started+1
        attempts=1
        previous=None
        unknown=None
        seen_preview=False
        ready=False
        while True:
            im=self.shot(n)
            kind=s.preview(im,qty)
            now=time.monotonic()
            if kind is not None:
                if previous==kind:
                    return kind,im
                seen_preview=True
            elif now-started>=1 and s.unsupported_review(im,qty,unknown):
                return None,im
            unknown=im if kind is None else None
            previous=kind
            if now>=deadline:
                im.save(self.log/f'check-{n}-{time.time_ns()}.png')
                raise Halt(f'จอ {n} ตรวจป๊อปอัปขาย {qty} ชิ้น ราคาชิ้นละ {s.PRICE:,} ทอง '
                           f'ไม่ผ่านภายใน 10 วินาที • กดเปิด {attempts} ครั้ง ยังไม่ยืนยันขาย')
            if (not seen_preview and attempts<3 and retry_at<=now<deadline-1
                    and s.retry_editor(im,original,qty)):
                if ready:
                    self.tap(n,804,468,.4)
                    attempts+=1
                    self.record('seller_preview_retry',screen=n,attempt=attempts,quantity=qty)
                    self.emit(f'จอ {n} • ยังอยู่หน้ากรอกราคา เปิดป๊อปอัปขายอีกครั้ง ({attempts}/3)')
                    retry_at=time.monotonic()+1.6
                    ready=False
                    continue
                ready=True
            else:
                ready=False
            self.pause(SELL_POLL if ready else .23)

    def prepare(self,n):
        while self.remaining[n]:
            self.open_chest_editor(n)
            qty=self.remaining[n][0]
            for x,y in ((730,146),(712,468),(730,185),(804,408),(465,408),(655,468),(655,468),(655,468)):
                if not s.editor(self.shot(n)):
                    raise Halt(f'จอ {n} หน้าใส่ราคาเปลี่ยน')
                self.tap(n,x,y,.23)
            k,im=self.open_sale_preview(n,qty)
            if k is None:
                self.dismiss_preview(n,im)
                with self.lock:
                    self.skipped[n]=self.skipped.get(n,())+(qty,)
                    self.remaining[n]=self.remaining[n][1:]
                    self.budget-=qty*s.PRICE
                self.record('unsupported_chest',screen=n,quantity=qty)
                self.emit(f'จอ {n} • ข้ามหีบนอกกลุ่มที่รองรับ {qty} กล่อง • ไม่กดยืนยัน')
                continue
            key=self.lot_key(k,n)
            if key in self.sent:
                if key not in self.cleared or key not in self.confirmed:
                    if k in getattr(self,'open_rows',{}).get(n,()):
                        # A small timed run can also have repeated kinds. Let the
                        # buyer settle the first listing before retrying this slot.
                        self.dismiss_preview(n,im,k)
                        return None
                    raise Halt(f'จอ {n} ยังตรวจผลกองก่อนหน้าไม่ครบ')
                key=(k,n,key[2]+1 if len(key)==3 else 2)
                self.latest[k,n]=key
            self.lots[key]=qty
            im.save(self.log/('preview-'+'-'.join(map(str,key))+'.png'))
            return k
        return None

    def dismiss_preview(self,n,original,kind=None):
        # Only back out of the review we just opened, never a posted listing.
        qty=self.remaining[n][0]
        im=self.shot(n)
        valid=(s.unsupported_review(im,qty,original) if kind is None
               else s.preview(im,qty)==kind and s.can_cancel_review(im))
        if not valid:
            raise Halt(f'จอ {n} ป๊อปอัปเปลี่ยนก่อนข้ามกอง')
        self.tap(n,410,450,.6)
        im=self.wait(n,lambda a:s.editor(a) or self.ready_stock(n,a),
                     'ปิดหน้าตรวจราคา',6,2)
        if s.editor(im):
            self.tap(n,867,41,.6)
        self.wait(n,lambda a:self.ready_stock(n,a),'กลับแท็บขายและตรวจของเดิม',6,2)

    def search(self,k):
        self.wait(1,s.buy_tab,'แท็บซื้อ')
        self.tap(1,675,75,.55)
        self.check()
        self.d[1].text(s.NAMES[k])
        self.pause(.72)
        # A recently submitted query can leave the old result table visible.
        # Only re-submit the search, never tap a row until its name matches.
        for attempt in range(3):
            self.wait(1,s.buy_tab,'ช่องค้นหา',5,2)
            self.tap(1,867,75,.75)
            deadline=time.monotonic()+4.5
            stable=0
            while True:
                im=self.shot(1)
                stable=stable+1 if buyer.matches(im,'search',k) else 0
                if stable>=2:
                    return im
                if time.monotonic()>=deadline:
                    break
                self.pause(.23)
            if attempt<2:
                self.record('stale_search',kind=k,attempt=attempt+1)
                self.emit(f'จอ 1 ตารางยังไม่ตรงกับ {s.NAMES[k]} • ค้นหาใหม่ {attempt+1}/2')
        im.save(self.log/f'search-{k}-{time.time_ns()}.png')
        raise Halt('จอ 1 ผลค้นหายังไม่ตรงกับ '+s.NAMES[k]+' • ไม่เปิดรายการ')

    def once(self,n,key,expected):
        if not self.live:
            raise Halt('โหมดตรวจไม่ส่งคำสั่งซื้อหรือขาย')
        self.check()
        if not expected(self.shot(n)):
            raise Halt(f'จอ {n} หน้าต่างยืนยันเปลี่ยนไป')
        self._submit(n,key)

    def _submit(self,n,key):
        if not self.live:
            raise Halt('โหมดตรวจไม่ส่งคำสั่งซื้อหรือขาย')
        with self.lock:
            self.check()
            if key in self.sent:
                raise Halt('กันการกดยืนยันซ้ำ')
            self.sent.add(key)
        self.record('intent',key=key,screen=n)
        self.tap(n,545,450,BUY_POLL if n==1 else .35)

    def registered(self,n,k,im):
        return s.listed(im,k,self.lot_size(k,n))

    def list_one(self,n,k):
        self.list_group([n],k)

    def list_group(self,group,k):
        if not self.live:
            raise Halt('โหมดตรวจไม่ส่งคำสั่งซื้อหรือขาย')
        group=sorted(group)
        if (not group or k not in s.NAMES or len(set(group))!=len(group)
                or any(n not in self.d or n not in range(2,11) or self.lot_key(k,n) in self.sent for n in group)):
            raise Halt('จอหรือชนิดหีบไม่ถูกต้อง หรือมีการยืนยันไปแล้ว')
        def validate(n):
            qty=self.lots.get(self.lot_key(k,n))
            if not qty or not self.remaining.get(n) or self.remaining[n][0]!=qty or s.preview(self.shot(n),qty)!=k:
                raise Halt(f'จอ {n} ป๊อปอัปขายเปลี่ยนก่อนยืนยัน')
        # The last preview check is a group barrier. No seller may submit
        # while another screen is still being validated, including screen 10.
        for _ in range(2):
            self.parallel(group,validate)
        started=time.monotonic()
        self.parallel(group,lambda n:self._post_listing(n,k))
        return started

    def _post_listing(self,n,k):
        key=self.lot_key(k,n)
        self._submit(n,key)
        # A slow post-confirm frame is not evidence that a tap failed.
        im=self.wait(n,lambda a:self.registered(n,k,a),f'รายการหลังลงขาย {s.NAMES[k]} {self.lots[key]} ชิ้น (จะไม่กดยืนยันซ้ำ) ',30,2,
                     read=self.seller_panel)
        im.save(self.log/('listed-'+'-'.join(map(str,key))+'.png'))
        with self.lock:
            self.confirmed.add(key)
            self.remaining[n]=self.remaining[n][1:]
        self.record('listed',screen=n,kind=k,quantity=self.lots[key],key=key)

    def wait_offer(self,k,sizes):
        if not sizes:
            raise Halt('ไม่มีจำนวนกองที่ยืนยันแล้วสำหรับหีบชนิดนี้')
        deadline=time.monotonic()+14
        refresh=time.monotonic()+2
        fast_until=refresh
        attempts=0
        seen=False
        # Reuse the first view of the next row only after the reward closed.
        previous,self._paid_row=self._paid_row,None
        if previous is not None and previous[0]==k:
            age=time.monotonic()-previous[1]
            if 0<=age<.25:
                seen=True
                self.pause(max(0,BUY_STABLE-age))
        late_dismissed=False
        reason='image'
        while time.monotonic()<deadline:
            im=self.shot(1)
            reason='loading'
            if not s.loading(im):
                reason=buyer.mismatch(im,'listing',k)
                if not reason:
                    if seen: return
                    seen=True
                    self.pause(BUY_STABLE)
                    continue
            seen=False
            if reason=='loading':
                self.pause(BUY_POLL)
                continue
            # A lingering overlay can be dismissed, never counted twice.
            if (self.receipts and not late_dismissed
                    and s.reward(im) and not s.listing_open(im)):
                self.tap(1,480,514,BUY_POLL)
                late_dismissed=True
                continue
            if attempts<2 and time.monotonic()>=refresh and s.listing_open(im):
                attempts+=1
                self.record('refresh',kind=k,field=reason,attempt=attempts)
                self.emit(f'จอ 1 ตรวจ {reason} ไม่ผ่าน • รีเฟรช {attempts}/2')
                self.tap(1,870,512,.7)
                refresh=time.monotonic()+3.5
            self.pause(BUY_POLL if time.monotonic()<fast_until else .18)
        im.save(self.log/f'offer-{k}-{time.time_ns()}.png')
        raise Halt(f'จอ 1 แถวแรกตรวจไม่ผ่าน ({reason}) • รีเฟรช {attempts} ครั้ง หยุดก่อนซื้อ')

    def wait_details(self,k,sizes):
        # Offers can reorder between list and tap. The dialog gives the
        # actual stack size, independent of the thumbnail and total price.
        deadline=time.monotonic()+9
        previous=None
        while True:
            im=self.shot(1)
            candidate=None
            # The white dialog panel itself triggers the list's loading
            # detector. Verify this screen by its own fields and button.
            reason='qty'
            for qty in sizes:
                reason=buyer.mismatch(im,'purchase',k,qty)
                if not reason:
                    if candidate is not None:
                        raise Halt('จอ 1 อ่านจำนวนในหน้าซื้อได้หลายค่า หยุดก่อนซื้อ')
                    candidate=qty
                elif reason!='qty':
                    break
            if candidate is not None and previous==candidate:
                return candidate
            if time.monotonic()>=deadline:
                im.save(self.log/f'check-1-{time.time_ns()}.png')
                if candidate is not None: reason='unstable'
                expected='/'.join(map(str,sizes))
                raise Halt(f'จอ 1 ตรวจรายละเอียดซื้อไม่ผ่าน ({reason}) • รอ {expected} ชิ้น '
                           f'ราคาต่อชิ้น {s.PRICE:,} ทอง เกิน 9 วินาที')
            previous=candidate
            self.pause(BUY_STABLE if candidate is not None else BUY_POLL)

    def settle(self,k,ordinal,qty):
        # Identical offers can remain visible during NOW LOADING. Only the
        # received-item overlay followed by a live list proves completion.
        key=(k,ordinal)
        self._paid_row=None
        if key in self.receipts:
            raise Halt('ผลยืนยันซ้ำ')
        started=time.monotonic()
        deadline=started+25
        dismiss=0
        again=0
        good=0
        notified=False
        im=None
        while time.monotonic()<deadline:
            im=self.shot(1)
            now=time.monotonic()
            if not notified and now-started>=3:
                self.emit(f'กอง {ordinal} • รอรับของและกลับหน้ารายการ • ไม่กดยืนยันซ้ำ')
                notified=True
            if s.loading(im):
                good=0
                self.pause(BUY_POLL)
                continue
            listing=s.listing_open(im)
            if not listing and s.reward(im):
                good=0
                if dismiss<4 and now>=again:
                    # Empty footer between Back and Refresh, outside any offer.
                    self.tap(1,480,514,BUY_POLL)
                    dismiss+=1
                    again=time.monotonic()+.45
                else:
                    self.pause(BUY_POLL)
                continue
            good=good+1 if dismiss and listing else 0
            if good>=2:
                self.check()
                self.receipts[key]=qty
                if buyer.matches(im,'listing',k):
                    self._paid_row=(k,now)
                self.record('paid',kind=k,ordinal=ordinal,proof='item_received',
                            quantity=qty,price=s.PRICE*qty,elapsed=round(now-started,3),
                            reward_taps=dismiss,next_row=self._paid_row is not None)
                im.save(self.log/f'paid-{k}-{ordinal}.png')
                return
            self.pause(BUY_STABLE if good else (BUY_POLL if now-started<3 else .25))
        if im is not None:
            im.save(self.log/f'unsettled-{k}-{ordinal}.png')
        self.record('payment_unverified',kind=k,ordinal=ordinal,reward_taps=dismiss)
        reason='ยังไม่กลับหน้ารายการ' if dismiss else 'ไม่พบป๊อปอัปรับไอเทม'
        raise Halt(f'กอง {ordinal} • {reason} ภายใน 25 วินาที • หยุดโดยไม่กดยืนยันซ้ำ')

    def buy_one(self,k,ordinal):
        if len(self.receipts)>=len(self.confirmed) or self.received_items*s.PRICE>=self.budget:
            raise Halt('ถึงจำนวนที่ลงขายหรืองบที่อนุมัติแล้ว')
        if (ordinal!=1+sum(t==k for t,i in self.receipts) or
            ordinal>sum(key[0]==k for key in self.confirmed)):
            raise Halt('จำนวนซื้อเกินรายการที่ลงขายจริง')
        if ('buy',k,ordinal) in self.sent:
            raise Halt('ส่งยืนยันกองนี้แล้ว ห้ามซื้อซ้ำ')
        sizes=self.outstanding(k)
        if not sizes or (self.received_items+min(sizes))*s.PRICE>self.budget:
            raise Halt('ไม่มีกองที่อยู่ในแผนซื้อ')
        self.wait_offer(k,sizes)
        self.record('offer_open',kind=k,ordinal=ordinal,unit_price=s.PRICE)
        self.tap(1,500,166,BUY_POLL)
        qty=self.wait_details(k,sizes)
        if (self.received_items+qty)*s.PRICE>self.budget:
            raise Halt('มูลค่าซื้อเกินแผนที่ตรวจไว้')
        self.tap(1,697,465,BUY_POLL)
        self.wait(1,lambda im:buyer.matches(im,'confirm',k,qty),'ป๊อปอัปซื้อ',9,2)
        self.once(1,('buy',k,ordinal),lambda im:buyer.matches(im,'confirm',k,qty))
        self.settle(k,ordinal,qty)

    def seller_progress(self,k,still_open,received):
        # Require two complete, matching panel scans after a batch of debits.
        # Partial updates must not count as a completed batch.
        if not 0<=received<=len(still_open):
            raise Halt('จำนวนที่จ่ายเกินกองที่ลงขาย')
        def state(n):
            im=self.seller_panel(n)
            if s.empty(im): return 'empty'
            if s.listed(im,k,self.lot_size(k,n)): return 'listed'
            return 'unknown'
        deadline=time.monotonic()+19
        refresh=0
        attempts=0
        candidate=None
        while True:
            rows=self.parallel(still_open,state)
            gone=[n for n,v in rows.items() if v=='empty']
            if len(gone)>received:
                raise Halt('มีรายการหายเกินยอดซื้อ อาจมีคนซื้อแทรก ตรวจตลาดก่อนเริ่มใหม่')
            if len(gone)==received and 'unknown' not in rows.values():
                if not received:
                    return set(still_open)
                if candidate==set(gone):
                    self.record('seller_check',kind=k,cleared=gone,received=received,remaining=len(still_open)-len(gone))
                    return set(still_open)-set(gone)
                candidate=set(gone)
            else:
                candidate=None
            if time.monotonic()>=deadline:
                unknown=[n for n,v in rows.items() if v=='unknown']
                if unknown:
                    for n in unknown:
                        self.shot(n).save(self.log/f'unresolved-{n}.png')
                    raise Halt('อ่านรายการขายไม่ได้ • จอ '+', '.join(map(str,unknown)))
                raise Halt('จำนวนรายการฝั่งขายไม่ตรงยอดที่จ่าย หยุดก่อนซื้อเพิ่ม')
            if (len(gone)<received and 'unknown' not in rows.values()
                    and attempts<len(SELL_REFRESH_DELAYS) and time.monotonic()>=refresh):
                def update(n):
                    im=self.shot(n)
                    if s.listed(im,k,self.lot_size(k,n)):
                        self.tap(n,445,512,0)
                        return True
                sent=self.parallel(set(still_open)-set(gone),update)
                refresh=time.monotonic()+SELL_REFRESH_DELAYS[attempts]
                attempts+=1
                self.record('seller_refresh',kind=k,attempt=attempts,sellers=[n for n in sent if sent[n]])
            self.pause(SELL_POLL if attempts<len(SELL_REFRESH_DELAYS) else .25)

    def run(self,approved,*,on_event=None):
        """Report durable events to a thread-safe observer for this run only."""
        if on_event is not None and not callable(on_event):
            raise TypeError('on_event must be callable')
        self._on_event = on_event
        try:
            return self._run(approved)
        finally:
            self._on_event = None

    def _run(self,approved):
        if not self.live:
            raise Halt('ยังไม่ได้ยืนยันเริ่มงาน')
        stock=self.start_plan(approved)
        if self.sent or self.receipts or self.budget<=0:
            raise Halt('ไม่พบกองใหม่สำหรับรอบนี้')
        pending={}
        while any(stock.values()):
            todo=[n for n,c in stock.items() if c and n not in pending]
            self.emit('ตรวจชื่อหีบ จำนวน และราคาต่อชิ้นก่อนลงขาย')
            for n,kind in self.parallel(todo,self.prepare).items():
                stock[n]=len(self.remaining[n])
                if kind is not None:
                    pending[n]=kind
            if not pending:
                if any(stock.values()):
                    raise Halt('มีหีบที่ยังตรวจผลการขายไม่ครบ')
                break
            k=min(pending.values())
            group=sorted(n for n,t in pending.items() if t==k)
            self.record('preparing',kind=k,sellers=group)
            self.emit(f'{s.NAMES[k]} • เตรียม {len(group)} กอง • จอ '+', '.join(map(str,group)))
            self.search(k)
            self.check_market()
            self.list_group(group,k)
            confirmed_at=time.time()
            wait_seconds=60
            self.record('waiting',kind=k,sellers=group,confirmed_at_epoch=confirmed_at,
                        expected_visible_at_epoch=confirmed_at+wait_seconds)
            self.emit(f'ตรวจรายการลงขายครบ {len(group)} จอ • {sum(self.lot_size(k,n) for n in group)} กล่อง')
            for remaining in range(wait_seconds,0,-1):
                if remaining%10==0:
                    self.emit(f'{s.NAMES[k]} • รอของขึ้นตลาด {remaining} วินาที')
                self.pause(1)
            # Search afresh to avoid using a stale quantity or an inactive button.
            self.search(k)
            self.wait(1,lambda im:buyer.matches(im,'search',k) and s.search_enabled(im),'ปุ่มรายการขาย',10)
            self.tap(1,872,166,BUY_POLL)
            still_open=self.seller_progress(k,set(group),0)
            previous=sum(t==k for t,i in self.receipts)
            self.record('buying',kind=k,sellers=group)
            for i in range(1,len(group)+1):
                started=time.monotonic()
                self.buy_one(k,previous+i)
                self.emit(f'{s.NAMES[k]} • รับของแล้ว {i}/{len(group)} กอง • รวม {self.received_items} กล่อง'
                          f' • กองนี้ {time.monotonic()-started:.1f} วินาที')
            self.emit(f'{s.NAMES[k]} • ตรวจจอขายทั้งชุด {len(group)} กอง')
            self.seller_progress(k,still_open,len(group))
            self.check_cleared(k,group)
            for n in group:
                stock[n]-=1
                del pending[n]
            self.record('settled',kind=k,sellers=group)
            self.emit(f'{s.NAMES[k]} • ตรวจกองขายค้างแล้ว 0 รายการ')
        if (self.received_items*s.PRICE!=self.budget or len(self.receipts)!=len(self.confirmed)
                or any(self.remaining.values())):
            raise Halt('จำนวนกองที่รับและลงขายไม่ตรงกับแผน')
        self.record('done',count=len(self.receipts),quantity=self.received_items,spent=self.budget)
        return len(self.receipts)

