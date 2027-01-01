"""One batch at a time. Only a fresh, explicitly enabled session may confirm trades."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import json
import logging
import os
import threading
import time
from balance import read_gold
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
        self.receipts = set()
        self.confirmed = set()
        self.budget = 0
        self.start = 0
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

    def wait(self,n,predicate,description,timeout=12,stable=1):
        deadline=time.monotonic()+timeout
        matches=0
        while True:
            im=self.shot(n)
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

    def scan(self):
        if set(self.d)!=set(range(1,11)) or len({d.index for d in self.d.values()})!=10:
            raise Halt('ต้องเปิด ghost m-1 ถึง ghost m-10 ให้ครบและไม่ซ้ำ')
        def stock(n):
            try:
                return s.inventory(self.shot(n))
            except ValueError as e:
                raise Halt(f'จอ {n} {e}') from e
        im = self.shot(1)
        if not s.buy_tab(im):
            raise Halt('ให้จอ 1 เปิดแท็บซื้อในตลาด')
        gold=read_gold(im)
        if gold is None:
            raise Halt('อ่านยอดทองจอ 1 ไม่ชัด')
        counts=self.parallel(range(2,11),stock)
        limit=sum(counts.values())*s.COST
        if read_gold(self.shot(1))!=gold:
            raise Halt('ยอดทองจอซื้อยังไม่นิ่ง')
        if limit>gold:
            raise Halt(f'จอ 1 มี {gold:,} ทอง ต้องใช้ {limit:,} ทอง')
        self.record('scan',stock=counts,balance=gold,budget=limit)
        return counts,gold

    def ready_stock(self,n,im):
        try:
            return s.inventory(im)>0
        except ValueError:
            return False

    def prepare(self,n):
        # The success toast covers the first icon for several frames. Never
        # open and close the editor just to identify the next box.
        self.wait(n,lambda im:self.ready_stock(n,im),'หีบช่องแรกและจำนวนที่ถูกต้อง',9,2)
        self.tap(n,587,135,.42)
        self.wait(n,s.editor,'หน้าใส่ราคา',8,2)
        for x,y in ((730,146),(712,468),(730,185),(804,408),(465,408),(655,468),(655,468),(655,468)):
            if not s.editor(self.shot(n)):
                raise Halt(f'จอ {n} หน้าใส่ราคาเปลี่ยน')
            self.tap(n,x,y,.23)
        self.wait(n,s.editor,'แป้นตัวเลข')
        self.tap(n,804,468,.4)  # Only opens the review dialog.
        im=self.wait(n,lambda a:s.preview(a) is not None,'ตรวจชนิด จำนวน 5 ยอด 5,000 และราคาต่อชิ้น 1,000',10,2)
        k=s.preview(im)
        if (k,n) in self.sent:
            raise Halt(f'พบกองซ้ำจอ {n} ชนิด {s.NAMES[k]}')
        im.save(self.log/f'preview-{k}-{n}.png')
        return k

    def dismiss_preview(self,n):
        im=self.shot(n)
        if s.preview(im) is not None:
            self.tap(n,410,450,.6)  # grey cancel on a verified, unsubmitted preview
            im=self.shot(n)
        if s.editor(im):
            self.tap(n,867,41,.6)
        self.wait(n,s.empty,'กลับหน้าแท็บขาย',6)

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
        return s.listed(im,k)

    def list_one(self,n,k):
        self.list_group([n],k)

    def list_group(self,group,k):
        if not self.live:
            raise Halt('โหมดตรวจไม่ส่งคำสั่งซื้อหรือขาย')
        group=sorted(group)
        if (not group or k not in s.NAMES or len(set(group))!=len(group)
                or any(n not in range(2,11) or (k,n) in self.sent for n in group)):
            raise Halt('จอหรือชนิดหีบไม่ถูกต้อง หรือมีการยืนยันไปแล้ว')
        def validate(n):
            if s.preview(self.shot(n))!=k:
                raise Halt(f'จอ {n} ป๊อปอัปขายเปลี่ยนก่อนยืนยัน')
        # The last preview check is a group barrier. No seller may submit
        # while another screen is still being validated, including screen 10.
        for _ in range(2):
            self.parallel(group,validate)
        started=time.monotonic()
        self.parallel(group,lambda n:self._post_listing(n,k))
        return started

    def _post_listing(self,n,k):
        self._submit(n,(k,n))
        # A slow post-confirm frame is not evidence that a tap failed.
        im=self.wait(n,lambda a:self.registered(n,k,a),'รายการหลังลงขาย (จะไม่กดยืนยันซ้ำ)',30,2)
        im.save(self.log/f'listed-{k}-{n}.png')
        with self.lock:
            self.confirmed.add((k,n))
        self.record('listed',screen=n,kind=k)

    def wait_offer(self,k,balance):
        deadline=time.monotonic()+14
        refresh=time.monotonic()+2
        fast_until=refresh
        attempts=stable=0
        # The last frame proving the debit can also prove the first
        # observation of the next row. Always re-read before tapping it.
        previous,self._paid_row=self._paid_row,None
        if previous is not None and previous[:2]==(k,balance):
            age=time.monotonic()-previous[2]
            if 0<=age<.25:
                stable=1
                self.pause(max(0,BUY_STABLE-age))
        late_dismissed=False
        reason='image'
        while time.monotonic()<deadline:
            im=self.shot(1)
            amount=read_gold(im)
            reason=buyer.mismatch(im,'listing',k) if amount==balance else 'balance'
            if not reason:
                stable+=1
                if stable>=2:
                    return
                self.pause(BUY_STABLE)
                continue
            stable=0
            # A late reward can cover the next row after gold has settled.
            # Dismiss only a verified overlay, never a visible market row.
            if (self.receipts and not late_dismissed and amount is None
                    and s.reward(im) and not s.listing_open(im)):
                self.tap(1,500,166,BUY_POLL)
                late_dismissed=True
                continue
            if reason!='balance' and attempts<2 and time.monotonic()>=refresh and s.listing_open(im):
                attempts+=1
                self.record('refresh',kind=k,field=reason,attempt=attempts)
                self.emit(f'จอ 1 ตรวจ {reason} ไม่ผ่าน • รีเฟรช {attempts}/2')
                self.tap(1,870,512,.7)
                refresh=time.monotonic()+3.5
            self.pause(BUY_POLL if time.monotonic()<fast_until else .18)
        im.save(self.log/f'offer-{k}-{time.time_ns()}.png')
        if reason=='balance':
            self.record('offer_balance_timeout',kind=k,expected=balance,observed=amount)
            raise Halt(f'ยอดทองก่อนซื้อไม่ตรง • รอ {balance:,} อ่านได้ {amount} ห้ามซื้อเพิ่ม')
        raise Halt(f'จอ 1 แถวแรกตรวจไม่ผ่าน ({reason}) • รีเฟรช {attempts} ครั้ง หยุดก่อนซื้อ')

    def settle(self,k,ordinal,before):
        # A confirmation is irreversible. Observe the existing purchase for
        # the entire settlement window; never resubmit or refresh here.
        key=(k,ordinal)
        self._paid_row=None
        if key in self.receipts:
            raise Halt('ผลยืนยันซ้ำ')
        started=time.monotonic()
        deadline=started+25
        dismiss=0
        again=0
        good=0
        after=before-s.COST
        last_readable=None
        irregular=0
        notified=False
        im=None
        while time.monotonic()<deadline:
            im=self.shot(1)
            now=time.monotonic()
            if not notified and now-started>=3:
                self.emit(f'กอง {ordinal} • รอยอดหลังซื้อ {after:,} ทอง • ยังไม่ซื้อกองถัดไป')
                notified=True
            if s.reward(im):
                good=0
                if dismiss<4 and now>=again:
                    self.tap(1,500,166,BUY_POLL)
                    dismiss+=1
                    again=time.monotonic()+.45
                else:
                    self.pause(BUY_POLL)
                continue
            current=read_gold(im) if s.listing_open(im) else None
            if current is not None:
                last_readable=current
            if current is not None and current not in (before,after):
                irregular+=1
                if irregular==1:
                    self.record('balance_pending',kind=k,ordinal=ordinal,before=before,
                                expected=after,observed=current,elapsed=round(now-started,3))
                    im.save(self.log/f'balance-pending-{k}-{ordinal}.png')
            good=good+1 if current==after else 0
            if good>=2:
                self.check()
                if buyer.matches(im,'listing',k):
                    self._paid_row=(k,after,now)
                self.receipts.add(key)
                self.record('paid',kind=k,ordinal=ordinal,before=before,after=after,
                            elapsed=round(now-started,3),irregular_frames=irregular,
                            reward_taps=dismiss,next_row=self._paid_row is not None)
                im.save(self.log/f'paid-{k}-{ordinal}.png')
                return
            self.pause(BUY_STABLE if good else (BUY_POLL if now-started<3 else .25))
        if im is not None:
            im.save(self.log/f'unsettled-{k}-{ordinal}.png')
        self.record('payment_unverified',kind=k,ordinal=ordinal,before=before,expected=after,
                    observed=last_readable,irregular_frames=irregular)
        last='อ่านไม่ได้' if last_readable is None else f'{last_readable:,}'
        raise Halt(f'กอง {ordinal} • รอยอดหลังซื้อ 25 วินาทีแล้ว ก่อนซื้อ {before:,} '
                   f'ต้องเหลือ {after:,} ล่าสุด {last} • หยุดโดยไม่กดยืนยันซ้ำ')

    def buy_one(self,k,ordinal):
        if len(self.receipts)>=len(self.confirmed) or (len(self.receipts)+1)*s.COST>self.budget:
            raise Halt('ถึงจำนวนที่ลงขายหรืองบที่อนุมัติแล้ว')
        if (ordinal!=1+sum(t==k for t,i in self.receipts) or
            ordinal>sum(t==k for t,n in self.confirmed)):
            raise Halt('จำนวนซื้อเกินรายการที่ลงขายจริง')
        before=self.start-len(self.receipts)*s.COST
        self.wait_offer(k,before)
        self.record('offer_open',kind=k,ordinal=ordinal)
        self.tap(1,500,166,BUY_POLL)
        self.wait(1,lambda im:buyer.matches(im,'purchase',k),'รายละเอียดซื้อ 5 ชิ้น 5,000 ทอง',9,2)
        self.tap(1,697,465,BUY_POLL)
        self.wait(1,lambda im:buyer.matches(im,'confirm',k),'ป๊อปอัปซื้อ',9,2)
        self.once(1,('buy',k,ordinal),lambda im:buyer.matches(im,'confirm',k))
        self.settle(k,ordinal,before)

    def seller_progress(self,k,still_open,received):
        # Require two complete, matching panel scans after a batch of debits.
        # Partial updates must not count as a completed batch.
        if not 0<=received<=len(still_open):
            raise Halt('จำนวนที่จ่ายเกินกองที่ลงขาย')
        def state(n):
            im=self.shot(n)
            if s.empty(im): return 'empty'
            if s.listed(im,k): return 'listed'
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
                raise Halt('จำนวนรายการฝั่งขายไม่ตรงยอดที่จ่าย หยุดก่อนซื้อเพิ่ม')
            if (len(gone)<received and 'unknown' not in rows.values()
                    and attempts<len(SELL_REFRESH_DELAYS) and time.monotonic()>=refresh):
                def update(n):
                    im=self.shot(n)
                    if s.listed(im,k):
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
        stock,self.start=self.scan()
        if (stock,self.start)!=approved:
            raise Halt('ยอดหรือจำนวนกองเปลี่ยน กรุณาตรวจใหม่')
        self.budget=sum(stock.values())*s.COST
        if self.sent or self.receipts or self.budget<=0:
            raise Halt('ไม่พบกองใหม่สำหรับรอบนี้')
        pending={}
        while any(stock.values()):
            todo=[n for n,c in stock.items() if c and n not in pending]
            self.emit('กำลังตรวจหีบและราคาก่อนลงขาย')
            pending.update(self.parallel(todo,self.prepare))
            k=min(pending.values())
            group=sorted(n for n,t in pending.items() if t==k)
            self.record('preparing',kind=k,sellers=group)
            self.emit(f'{s.NAMES[k]} • เตรียม {len(group)} กอง • จอ '+', '.join(map(str,group)))
            self.search(k)
            if read_gold(self.shot(1))!=self.start-len(self.receipts)*s.COST:
                raise Halt('ยอดทองจอ 1 เปลี่ยนก่อนลงขาย')
            self.list_group(group,k)
            confirmed_at=time.time()
            wait_seconds=60
            self.record('waiting',kind=k,sellers=group,confirmed_at_epoch=confirmed_at,
                        expected_visible_at_epoch=confirmed_at+wait_seconds)
            self.emit(f'ตรวจรายการลงขายครบ {len(group)} จอ • {len(group)*s.SIZE} กล่อง')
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
                self.emit(f'{s.NAMES[k]} • ยอดตรง {i}/{len(group)} กอง • รวม {len(self.receipts)*s.SIZE} กล่อง'
                          f' • กองนี้ {time.monotonic()-started:.1f} วินาที')
            self.emit(f'{s.NAMES[k]} • ตรวจจอขายทั้งชุด {len(group)} กอง')
            self.seller_progress(k,still_open,len(group))
            for n in group:
                stock[n]-=1
                del pending[n]
            self.record('settled',kind=k,sellers=group)
            self.emit(f'{s.NAMES[k]} • ตรวจกองขายค้างแล้ว 0 รายการ')
        if len(self.receipts)*s.COST!=self.budget or len(self.receipts)!=len(self.confirmed):
            raise Halt('ยอดสุดท้ายไม่ตรง')
        self.record('done',count=len(self.receipts),spent=self.budget)
        return len(self.receipts)

