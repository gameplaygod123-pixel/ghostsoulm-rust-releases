"""Build the complete desktop from its verified 0.2.5 base and the included sources."""
from pathlib import Path
import argparse,hashlib,struct,subprocess,shutil,re

BASE=Path(__file__).resolve().parent
SOURCE=BASE/'baseline.bin'
ORIGINAL='27fecf2ddbf3500c1676c338417edafe7db169fe8128c2b3636261832dea733c'
VERSION=(BASE/'bundle/VERSION').read_text(encoding='utf-8').strip()
if not re.fullmatch('v[0-9][.][0-9][.][0-9]',VERSION): raise ValueError('Use a six-byte version such as v0.3.0')
DESKTOP=f'GhostSoulM-Rust-{VERSION}.exe'
HELPER=DESKTOP.replace('Rust','Gems')

def need(ok):
    if not ok: raise RuntimeError('Not the expected 0.2.5 build/layout')
def build(test=False):
    src=SOURCE.read_bytes()
    need(hashlib.sha256(src).hexdigest()==ORIGINAL)
    target=BASE/('qa' if test else 'release')
    target.mkdir(exist_ok=True)
    image=bytearray(src)
    def replace(rva,original,new):
        off=rva-(0xc00 if 0x1000<=rva<0x6e4400 else 0x2400)
        need(len(original)==len(new) and src[off:off+len(original)]==original)
        image[off:off+len(original)]=new
    subprocess.run(['rustc','--crate-type','lib','--emit=obj','-Copt-level=s','sales_path.rs','-o',str(target/'sales_path.obj')],cwd=BASE,check=True)
    code=(target/'sales_path.obj').read_bytes()
    need(code[20:25]==b'.text')
    size,pointer,rel=struct.unpack_from('<III',code,36)
    need(size>0x1c0 and not rel)
    picker=code[pointer:pointer+0x113]
    replace(0x4bb06,bytes.fromhex('4d85e4742631d24d89e0e85ba258004885c00f84be0e00004989c54889c14c89f24d89e0e8b96c6900eb0641bd010000004c89a42400010000'),picker[:57])
    replace(0x4bbf6,bytes.fromhex('4885ff7412e8384269004889c131d24d89f0e8f341690041bc0800000041b808000000'),picker[0xf0:])
    # Lv.60 scanner in this exact baseline. The leaf fits in existing .text
    # padding; no change to file size, section permissions or data offsets.
    gate=code[pointer+0x120:pointer+0x1c0]
    need(src[0x188:0x18d]==b'.text' and
         struct.unpack_from('<IIII',src,0x190)==(0x6e3348,0x1000,0x6e3400,0x400))
    start=0x6e4350
    need(start+len(gate)<=0x6e4400)
    replace(start,bytes(len(gate)),gate)
    image[0x190:0x194]=struct.pack('<I',start+len(gate)-0x1000)
    dispatch=0x2d1aca
    replace(dispatch,bytes.fromhex('8b8424e0000000'),
            b'\xe8'+struct.pack('<i',start-dispatch-5)+b'\x90\x90')
    # Wait for inertial scrolling to finish. Re-use the original delay
    # multiplier, three claim attempts and two-frame CLEAR verification.
    need(struct.unpack_from('<d',src,0x844d90-0x2400)==(1.5,))
    replace(0x2d19c4,bytes.fromhex('f20f593d24305700'),
            bytes.fromhex('f20f593d')+struct.pack('<i',0x844d90-0x2d19cc))
    for rva in (0x2d1ae1,0x2d1d0c):
        replace(rva,bytes.fromhex('83ff01'),bytes.fromhex('83ff0a'))
    # Native 540p only. Leave the separate full-resolution path intact.
    replace(0x31f04d,struct.pack('<f',.95),struct.pack('<f',.925))
    old='ขายเต็มจำนวน'.encode()
    for rva,label in [(0x6ee344,'ขายรอบเดียว'),(0x6f0619,'ลงขาย')]:
        replace(rva,old,label.encode().ljust(len(old)))
    # The original dialog shows the first selection. Only ghost m-1 can
    # actually buy, regardless of the order of the selected MuMu indices.
    for rva,before,after in [
        (0x6f05db,'จอแรกซื้อ • จอที่เหลือ','จอ 1 ซื้อ • จอที่เลือก'),
        (0x6f1f34,'จอซื้อ: ','จอแรก: '),
        (0x6f1f60,' จอ\nราคา 1,000 ทองต่อชิ้น ขายเต็มจำนวน ยืนยันเริ่มงานหรือไม่?',
                  ' จอ\nต้องเลือกจอ 1 ซื้อคืน • 1,000 ทองต่อชิ้น\nยืนยันขายเต็มกอง?'),
        (0x6f203c,'เลือก 2 จอขึ้นไป • จอแรกซื้อ จอที่เหลือขาย','เลือกจอ 1 ซื้อคืน และจอขายอย่างน้อย 1 จอ'),
    ]:
        replace(rva,before.encode(),after.encode().ljust(len(before.encode())))
    old='รองรับ 960×540 และ 1920×1080  •  เปิดแท็บซื้อที่จอแรก และแท็บขายที่จอที่เหลือ'.encode()
    new='960×540 • เลือกจอ 1 ซื้อคืน และเลือกจอขายอย่างน้อย 1 จอ'.encode()
    replace(0x6f0693,old,new.ljust(len(old)))
    for rva in (0x6ed907,0x6eef23,0x6ef552,0x6f1329,0x6f400b):
        replace(rva,b'v0.2.5',VERSION.encode())
    if test:
        # Keep device enumeration but reject the older trade dispatch in this QA build.
        for rva in (0x45ab2,0x47d2b,0x47dd7):
            replace(rva,b'trad',b'xxxx')
    need(len(src)==len(image))
    (target/DESKTOP).write_bytes(image)
    subprocess.run(['rustc','--edition=2021','-O',*(['--cfg','sale_test'] if test else []),'worker.rs','-o',str(target/HELPER)],cwd=BASE,check=True)
    print('QA' if test else 'Desktop',target,hashlib.sha256(image).hexdigest())
    return target
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--test',action='store_true')
    build(ap.parse_args().test)

