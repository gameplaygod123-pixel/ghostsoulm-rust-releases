"""Timed sales. Verify each reward and reconcile sellers per batch."""
from collections import deque
import time
from flow import Session, Halt, BUY_POLL, SELL_POLL, SELL_REFRESH_DELAYS
import seller as s
import buyer

# Nine independent editors now run together, taking about one editor's
# duration. This is a head start, not a deadline for slow devices.
PREPARE_LEAD = 5


class TimedSession(Session):
    def __init__(self,*args,gap,**kwargs):
        super().__init__(*args,**kwargs)
        if not 1<=gap<=300:
            raise Halt('ระยะขายต้องอยู่ระหว่าง 1 ถึง 300 วินาที')
        self.gap=gap
        self.open_rows={}
        self.queue=deque()
        self.stock={}
        self.next_sale=0
        self.current=None
        self.batch_size=0
        self.drain_before_wave=False

    def ready_stock(self,n,im):
        try:
            return (self.seller_rows(n,im)==self.open_rows[n]
                    and bool(self.remaining[n])
                    and s.stack_sizes(im)==self.skipped.get(n,())+self.remaining[n])
        except ValueError:
            return False

    def registered(self,n,k,im):
        # The newest item is at the top even when the previous item is
        # still being bought. Never accept another type's confirmation.
        return self.seller_rows(n,im)==(k,)+self.open_rows[n]

    def reconcile(self,paid=None,received=1):
        """Require the same set of exactly N removals in two complete scans."""
        watched=[n for n,rows in self.open_rows.items() if rows]
        if paid is not None and not 1<=received<=sum(paid in self.open_rows[n] for n in watched):
            raise Halt('จำนวนที่จ่ายไม่ตรงกับกองที่ลงขาย')
        if not watched:
            return
        started=time.monotonic()
        deadline=started+17
        refresh=0
        attempts=0
        candidate=None
        while True:
            rows=self.parallel(watched,lambda n:self.seller_rows(n,self.seller_panel(n)))
            missing=[]
            unknown=[]
            for n,actual in rows.items():
                expected=self.open_rows[n]
                if actual is None:
                    unknown.append(n)
                elif actual!=expected:
                    if paid in expected and actual==tuple(k for k in expected if k!=paid):
                        missing.append(n)
                    else:
                        raise Halt(f'จอ {n} รายการขายเปลี่ยนโดยไม่ตรงกับยอดซื้อ • ตรวจตลาดก่อนทำต่อ')
            if len(missing)>received:
                raise Halt('มีรายการขายหายเกินยอดซื้อของชุดนี้ หยุดตรวจสอบ')
            if not unknown and (paid is None or len(missing)==received):
                if paid is None: return
                cleared=tuple(sorted(missing))
                if candidate==cleared:
                    for n in cleared:
                        self.open_rows[n]=rows[n]
                    self.record('seller_check',kind=paid,cleared=list(cleared),received=received,
                                remaining=sum(paid in row for row in self.open_rows.values()),
                                refreshes=attempts,elapsed=round(time.monotonic()-started,3))
                    return cleared
                candidate=cleared
            else:
                candidate=None
            now=time.monotonic()
            if now>=deadline:
                for n in unknown or watched:
                    self.shot(n).save(self.log/f'unresolved-{n}.png')
                if unknown:
                    raise Halt('อ่านรายการขายไม่ได้ • จอ '+', '.join(map(str,unknown)))
                raise Halt('รายการฝั่งขายไม่ตรงยอดจ่ายของชุดนี้ หยุดก่อนเริ่มชุดถัดไป')
            # A seller may already show a completed transaction while a
            # different screen still needs refreshing. Leave cleared rows alone.
            if (paid is not None and len(missing)<received and not unknown
                    and attempts<len(SELL_REFRESH_DELAYS) and now>=refresh):
                def update(n):
                    im=self.shot(n)
                    if s.sell_tab(s.frame(im)) and self.seller_rows(n,im)==self.open_rows[n]:
                        self.tap(n,445,512,0)
                        return True
                refresh_ids=[n for n in watched if n not in missing and paid in self.open_rows[n]]
                sent=self.parallel(refresh_ids,update)
                refresh=time.monotonic()+SELL_REFRESH_DELAYS[attempts]
                attempts+=1
                self.record('seller_refresh',kind=paid,attempt=attempts,
                            sellers=[n for n in sent if sent[n]],elapsed=round(time.monotonic()-started,3))
            self.pause(SELL_POLL if candidate is not None or attempts<len(SELL_REFRESH_DELAYS) else .25)

    def offer_wave(self):
        # Small, distinct inventories keep the original staggered schedule.
        # Repeated stacks use one slot per seller until this wave has settled.
        count=max(self.stock.values())
        screens=[n for n,c in self.stock.items() if c and (self.drain_before_wave or c==count)]
        self.reconcile()
        self.check_market()
        self.record('wave_start',sellers=screens)
        self.emit('ตรวจชื่อหีบ จำนวน และราคาต่อชิ้นก่อนลงขาย • จอ '+', '.join(map(str,screens)))
        kinds=self.parallel(screens,self.prepare)
        for n,k in kinds.items():
            self.stock[n]=len(self.remaining[n])
            if k is None and self.stock[n]:
                if not self.queue:
                    raise Halt(f'จอ {n} ยังมีกองที่ไม่ได้ตรวจผล')
                self.drain_before_wave=True
        for k in sorted(set(kinds.values())-{None}):
            group=[n for n in screens if kinds[n]==k]
            if k not in s.NAMES or any(self.lot_key(k,n) in self.sent for n in group):
                raise Halt('ชนิดหีบไม่ถูกต้องหรือมีการยืนยันไปแล้ว')
            self.record('preparing',kind=k,sellers=group)
            if not self.confirmed:
                self.search(k)
            remaining=self.next_sale-time.monotonic()
            if remaining>0:
                self.emit(f'{s.NAMES[k]} • เตรียมครบ {len(group)} จอ • รอยืนยัน {remaining:.1f} วินาที')
                self.pause(remaining)
            self.check_market()
            started=self.list_group(group,k)
            self.next_sale=started+self.gap
            for n in group:
                self.stock[n]-=1
                self.open_rows[n]=(k,)+self.open_rows[n]
            confirmed=time.time()
            self.queue.append([k,len(group),time.monotonic()+60])
            self.record('waiting',kind=k,sellers=group,confirmed_at_epoch=confirmed,
                        expected_visible_at_epoch=confirmed+60)
            items=sum(self.lot_size(k,n) for n in group)
            self.emit(f'{s.NAMES[k]} • ตรวจรายการลงขายครบ {len(group)} กอง • {items} กล่อง • รอขึ้นตลาด 60 วินาที')
        self.reconcile()

    def receive(self):
        k,left,ready=self.queue[0]
        if self.current!=k:
            self.search(k)
            self.wait(1,lambda im:buyer.matches(im,'search',k) and s.search_enabled(im),
                      'ปุ่มรายการขาย',10,2)
            self.tap(1,872,166,BUY_POLL)
            self.reconcile()
            if not 1<=left<=sum(k in rows for rows in self.open_rows.values()):
                raise Halt('กองพร้อมซื้อเกินรายการขายของชุดนี้')
            self.batch_size=left
            self.current=k
        started=time.monotonic()
        ordinal=1+sum(kind==k for kind,_ in self.receipts)
        self.record('buying',kind=k,ordinal=ordinal,left=left)
        self.buy_one(k,ordinal)
        self.emit(f'{s.NAMES[k]} • รับของแล้ว {self.batch_size-left+1}/{self.batch_size} กอง • รวม {self.received_items} กล่อง'
                  f' • กองนี้ {time.monotonic()-started:.1f} วินาที')
        if left==1:
            self.emit(f'{s.NAMES[k]} • ตรวจจอขายทั้งชุด {self.batch_size} กอง')
            cleared=self.reconcile(paid=k,received=self.batch_size)
            self.check_cleared(k,cleared)
            self.queue.popleft()
            self.current=None
            self.batch_size=0
            if not any(k in row for row in self.open_rows.values()):
                self.record('settled',kind=k)
        else:
            self.queue[0][1]-=1

    def _run(self,approved):
        if not self.live or self.sent or self.receipts or self.confirmed:
            raise Halt('ต้องเปิดงานใหม่และยืนยันก่อนเริ่ม')
        self.stock=self.start_plan(approved)
        self.drain_before_wave=any(count>3 for count in self.stock.values())
        if self.budget<=0:
            raise Halt('ไม่พบกองใหม่สำหรับรอบนี้')
        self.open_rows={n:() for n in self.stock}
        deferred=False
        while any(self.stock.values()) or self.queue:
            self.check()
            now=time.monotonic()
            can_prepare=any(self.stock.values()) and not (self.drain_before_wave and self.queue)
            prepare_at=self.next_sale-PREPARE_LEAD if can_prepare else float('inf')
            buy_at=self.queue[0][2] if self.queue else float('inf')
            # Finish buying and verifying the whole batch before any new
            # editor can cover the seller panels.
            if now>=buy_at and (self.current is not None or now<prepare_at):
                if now>=prepare_at and not deferred:
                    self.emit('ซื้อชุดปัจจุบันให้ครบก่อนเตรียมขายชุดถัดไป')
                    deferred=True
                self.receive()
            elif now>=prepare_at:
                deferred=False
                self.offer_wave()
            else:
                self.pause(min(prepare_at,buy_at)-now)
        if (self.received_items*s.PRICE!=self.budget or len(self.receipts)!=len(self.confirmed)
                or any(self.open_rows.values()) or any(self.remaining.values())):
            raise Halt('จำนวนกองที่รับและลงขายไม่ตรงกับแผน หรือมีรายการค้าง')
        self.record('done',count=len(self.receipts),quantity=self.received_items,spent=self.budget)
        return len(self.receipts)

