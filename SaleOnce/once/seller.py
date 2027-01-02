"""Image checks for full-stack listings on the Thai 960x540 market."""
from pathlib import Path
from functools import lru_cache
import numpy as np
from PIL import Image
import market_digits
import stock_digits

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'seller-data'
NAMES = {2:'หีบอัญมณีเครื่องประดับ', 3:'หีบอัญมณีเกราะ', 4:'หีบอัญมณีอาวุธ'}
PRICE = 1000
# Reference images shipped with the original detector contain five items.
REFERENCE_QTY = 5

def frame(image):
    if image.size == (1920,1080):
        image = image.resize((960,540),Image.Resampling.BILINEAR)
    if image.size != (960,540):
        raise ValueError('รองรับจอ 960×540 เท่านั้น')
    return np.asarray(image.convert('RGB')).astype('float32')

def crop(a, r):
    x,y,u,v = r
    return a[y:v,x:u]

@lru_cache(maxsize=16)
def ref(key):
    with Image.open(DATA/f'{key}.png') as im:
        return frame(im)

def corr(a,b):
    u = a - a.mean()
    v = b - b.mean()
    return float((u*v).sum() / max(1, (float((u*u).sum())*float((v*v).sum()))**0.5))

def same(a,b,rect,threshold=.93,delta=18):
    src,dst = crop(a,rect),crop(b,rect)
    return abs(float(src.mean()-dst.mean())) <= delta and corr(src,dst) >= threshold

def sell_tab(a):
    return same(a,ref('empty'),(192,61,351,92)) and same(a,ref('empty'),(687,63,744,90),.9)

def empty(image):
    a = frame(image)
    return (sell_tab(a) and same(a,ref('empty'),(133,502,180,526),.94)
            and np.abs(a[141:454,25:523] - ref('empty')[141:454,25:523]).mean() < 3)

def inventory(image):
    return len(inventory_sizes(image))

def inventory_sizes(image):
    if not empty(image):
        raise ValueError('ต้องอยู่แท็บขายที่ว่าง 0/20 และเลือกหมวดกล่อง')
    return stack_sizes(image)

def stack_sizes(image):
    """Read each consecutive ordinary chest, in the game's inventory order."""
    a=frame(image)
    sizes=[]
    for col in range(4):
        offset=81*col
        rect=(570,117,605,151)
        icon = crop(a,(570+offset,117,605+offset,151))
        sample = crop(ref('empty'),rect)
        if corr(icon,sample) < .86:
            break
        if col == 3:
            raise ValueError('พบเกินสามกอง กรุณาแยกหีบ Artisan ออกก่อน')
        qty=stock_digits.quantity(image,col)
        if type(qty) is not int or qty<1:
            raise ValueError(f'อ่านจำนวนหีบช่อง {col+1} ไม่ชัด')
        sizes.append(qty)
    return tuple(sizes)

def stock(image):
    """Count stacks with zero to three verified rows pending."""
    if listings(image) is None:
        raise ValueError('ยืนยันรายการขายทั้งหมดหรือหมวดกล่องไม่ได้')
    return len(stack_sizes(image))

def unpriced_editor(image):
    """Recognize an unsubmitted sell form. Never use this to enter a price."""
    if not isinstance(image,Image.Image) or image.size not in ((960,540),(1920,1080)):
        return False
    # Most frames are normal seller panels. Avoid decoding a full frame
    # unless the top-left corner of the red close button is visible.
    scale=image.width//960
    if image.mode=='RGB':
        r,g,b=image.getpixel((855*scale,31*scale))
        if r<180 or g>123 or b>110:
            return False
    a=frame(image)
    blank=ref('blank-editor')
    # Dialog heading, X, labels, keypad, MAX, reset, zero total and zero
    # unit price. The item on the left may be unrelated to the sale.
    return all(same(a,blank,r,.96,7) for r in (
        (854,29,879,53),(581,48,728,71),(457,137,561,193),
        (454,394,522,427),(691,453,733,484),(771,391,836,426),
        (737,89,843,113),(766,176,848,194)))

def editor(image):
    a = frame(image)
    b = ref('sell2')
    # The captured reference for these controls is dimmed behind the dialog.
    # Compare shape and require the undimmed brightness before keypad entry.
    return (a[147:340,103:254].mean() > 178 and a[382:434,751:853,0].mean() > 145
            and a[34:48,853:879,0].mean() > 152
            and corr(a[27:54,851:882],b[27:54,851:882]) > .86
            and corr(a[48:92,112:155],b[48:92,112:155]) > .86
            and corr(a[459:485,701:739],b[459:485,701:739]) > .75)

def retry_editor(image,original,qty):
    """Only the unchanged chest form can reopen review. Never submit here."""
    if not editor(image) or loading(image):
        return False
    a=frame(image)
    # Compare the chest title against this seller's original form, not
    # the example item. The same controls serve all three chest kinds.
    if not same(a,frame(original),(175,46,409,77),.98,4):
        return False
    template=ref('filled-editor')
    if not all(same(a,template,r,.96,9) for r in (
            (581,48,728,71),(457,137,560,193),(754,447,855,489))):
        return False
    if not market_digits.editor_quantity(image,qty):
        return False
    # Check the entire digit area, including blank space left of 1,000.
    rect=(690,174,850,195)
    expected=crop(template,rect)
    if image.width==1920:
        # Double-sized archives are reconstructed from the native frame.
        patch=Image.fromarray(expected.astype('uint8'))
        expected=np.asarray(patch.resize((320,42),Image.Resampling.BILINEAR).resize(
            patch.size,Image.Resampling.BILINEAR),dtype=np.float32)
    return bool(np.abs(crop(a,rect)-expected).max()<=6)

def preview(image,qty=REFERENCE_QTY):
    """Return the actual kind only when title, buttons, icon and all numbers agree."""
    if type(qty) is not int or qty<1: return None
    original=image
    if image.size == (960,540):
        image=image.resize((1920,1080),Image.Resampling.BILINEAR)
    a = frame(image)
    b = ref('sell2')
    if not all(same(a,b,r,.92) for r in (
            (415,60,548,88),(354,110,412,167),(355,435,600,463),
            (340,186,455,237),(342,269,468,342))):
        return None
    fields=[(578,271,620,293)]  # unit price, always 1,000
    if qty==REFERENCE_QTY:
        fields.extend(((590,188,620,209),(578,214,620,236)))
    elif not market_digits.matches(original,'preview',qty):
        return None
    for rect in fields:
        obs,expected = crop(a,rect),crop(b,rect)
        # Check the worst five-pixel-wide patch, as well as the whole field.
        # A single wrong digit must not be hidden by the surrounding whitespace.
        diff = np.abs(obs-expected).mean(2)
        if corr(obs,expected)<.946 or np.max(diff)>46 or np.max(diff.mean(0))>9:
            return None
    matches = [k for k in NAMES if same(a,ref('sell'+str(k)),(424,123,605,156),.945,8)]
    return matches[0] if len(matches)==1 else None

def listed(image,kind,qty=REFERENCE_QTY):
    if type(kind) is not int or kind not in NAMES:
        return False
    if qty!=REFERENCE_QTY:
        return listings(image,{kind:qty})==(kind,)
    a = frame(image)
    b = ref('listed'+str(kind))
    # Only compare the first listing. Ignore the transient success toast.
    # เกราะ and อาวุธ share the same long prefix and 0.927 correlation.
    # Check the distinguishing suffix separately from the complete name.
    return (sell_tab(a) and same(a,b,(27,154,74,196),.88)
            and same(a,b,(84,152,225,175),.945,12)
            and same(a,b,(157,152,225,175),.90,12)
            and same(a,b,(286,164,350,191),.91)
            and same(a,b,(411,163,509,189),.9)
            and same(a,ref('listed2'),(134,500,184,527),.9))

# Although the pitch is 77 pixels, digit antialiasing differs between rows.
# timed2/3 store only the counter and the corresponding row's number fields
# moved to first-row coordinates. The same chest and title templates apply.
_ROW_PITCH = 77
_COUNTERS = ('empty', 'listed2', 'timed2', 'timed3')

def _number_matches(a, b, rect, peak, column):
    src, dst = crop(a,rect), crop(b,rect)
    diff = np.abs(src-dst).mean(2)
    return (corr(src,dst) >= .98 and diff.max() <= peak
            and diff.mean(0).max() <= column)

def _row_kind(a, index, image, expected):
    row = a[index*_ROW_PITCH:]
    digits = ref(_COUNTERS[index+1])
    common = ref('listed2')
    # Ignore the toast above the row. Verify the quantity label, entire
    # price and cancel button. The reference row also has a fixed badge.
    if not (same(row,common,(27,154,74,181),.94,10)
            and same(row,common,(411,163,509,189),.96,10)):
        return None
    kinds = [k for k in NAMES
             if same(row,ref(f'listed{k}'),(84,152,225,175),.945,10)
             and same(row,ref(f'listed{k}'),(157,152,225,175),.90,10)]
    if len(kinds)!=1:
        return None
    kind=kinds[0]
    qty=REFERENCE_QTY if expected is None else expected.get(kind)
    if type(qty) is not int or qty<1: return None
    if qty==REFERENCE_QTY:
        if not (same(row,common,(27,154,74,196),.94,10)
                and _number_matches(row,digits,(60,181,78,203),35,13)
                and _number_matches(row,digits,(84,181,159,204),16,4)
                and _number_matches(row,digits,(266,164,374,191),24,6)):
            return None
    elif not market_digits.matches(image,'listed',qty,row=index):
        return None
    return kind

def listings(image,expected=None):
    """Top-to-bottom kinds, () for an empty seller tab or None if uncertain."""
    original=image
    if image.size == (960,540):
        image = image.resize((1920,1080),Image.Resampling.BILINEAR)
    a = frame(image)
    if not sell_tab(a):
        return None
    # The fixed '/20' dominates a whole-counter comparison. Verify the
    # changing digit separately and require a blank panel after the last row.
    counts = [n for n,key in enumerate(_COUNTERS)
              if same(a,ref(key),(135,503,178,525),.97,10)
              and _number_matches(a,ref(key),(140,505,151,524),24,13)]
    if len(counts) != 1:
        return None
    count = counts[0]
    tail = (25,143+count*_ROW_PITCH,523,449)
    if np.max(np.abs(crop(a,tail)-crop(ref('empty'),tail))) > 6:
        return None
    rows = tuple(_row_kind(a,i,original,expected) for i in range(count))
    return None if None in rows else rows

def buy_tab(image):
    a=frame(image)
    return (same(a,ref('buy'),(39,63,166,92),.94)
            and same(a,ref('buy'),(824,58,912,88),.89))

def listing_open(image):
    a=frame(image)
    return buy_tab(image) and same(a,ref('list'),(173,497,306,526),.90)

def search_enabled(image):
    a=frame(image)
    return bool((a[151:179,817:925,1] - a[151:179,817:925,0]).mean()>43)

def loading(image):
    # The game leaves the whole first offer visible underneath NOW LOADING.
    # Require the white sprite and lettering together, outside the offer.
    scale = 2 if image.size == (1920,1080) else 1
    area = image.crop(tuple(scale*n for n in (421,233,538,302))).convert('RGB')
    if scale==2:
        area=area.resize((117,69),Image.Resampling.BILINEAR)
    white=np.min(np.asarray(area),axis=2)>243
    return bool(white[:49,43:76].sum()>120 and white[54:].sum()>30
                and white[:49,:34].sum()<100)

def reward(image):
    # A darkened list with the gold "received item" banner. The dismiss tap
    # is outside the confirmation buttons. Never tap a bright purchase dialog.
    a = frame(image)
    r,g,b = np.moveaxis(a[180:232,363:598],2,0)
    gold=(r>187)&(g>122)&(b<128)&(r-b>95)
    return (a[120:175,349:606].mean() < 135 and a[271:366,360:600].mean() < 140
            and int(gold.sum())>110 and gold[:,:85].sum()>15 and gold[:,145:].sum()>15)
