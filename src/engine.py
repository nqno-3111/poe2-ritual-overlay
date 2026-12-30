"""หาตาราง Ritual ในภาพหน้าจอ แล้วเทียบไอคอนแต่ละช่องกับไอคอนอ้างอิง (ไม่ยุ่งกับเกม ทำงานกับภาพนิ่งล้วน)"""
from dataclasses import dataclass, field

import cv2
import numpy as np

COLS, ROWS = 12, 10
S = 32                          # ขนาดหนึ่งช่องหลังย่อ (พิกเซล)
CELL_PER_HEIGHT = 105.3 / 2160  # ขนาดช่องเทียบกับความสูงหน้าจอ
SOFT = .6                       # ความเบลอตอนเทียบ
BG = (25, 3, 3)                 # พื้นน้ำเงินเข้มหลังไอเทม (BGR)


@dataclass
class Grid:
    x: float
    y: float
    pitch: float
    score: float = 0.0

    def rect(self, col, row, w=1, h=1):
        p = self.pitch
        return self.x + col * p, self.y + row * p, w * p, h * p


@dataclass
class Hit:
    col: int
    row: int
    w: int
    h: int
    score: float
    names: list = field(default_factory=list)   # ตัวที่ใช่ที่สุดอยู่หน้า ตัวที่แยกจากกันไม่ออกตามหลัง
    unknown: bool = False
    deferred: bool = False                      # จองไว้แล้ว (กรอบทองพร้อมตรามุมขวาล่าง)


# ---------- หาตาราง ----------
def _line_maps(img):
    """เส้นตารางสีน้ำตาล: แดงมากกว่าน้ำเงิน และสว่างกว่าข้างๆ"""
    b, _, r = cv2.split(img)
    warm = cv2.subtract(r, b)
    r2 = max(2, round(img.shape[0] / 540))
    k = 2 * r2 + 1

    def resp(axis):
        ksize = (k, 1) if axis == 1 else (1, k)
        opened = cv2.morphologyEx(warm, cv2.MORPH_OPEN, np.ones(ksize[::-1], np.uint8))
        return np.minimum(cv2.subtract(warm, opened), 40).astype(np.float32) / 40
    return resp(1), resp(0)


def _score_map(v, h, p):
    """คะแนนของทุกตำแหน่งมุมซ้ายบนที่เป็นไปได้ เมื่อช่องกว้าง p พิกเซล"""
    H, W = v.shape
    gh, gw = int(round(ROWS * p)), int(round(COLS * p))
    if gh + 3 >= H or gw + 3 >= W:
        return None
    iv = cv2.integral(v)[:, 1:] - cv2.integral(v)[:, :-1]      # สะสมลงตามแนวตั้ง
    ih = cv2.integral(h)[1:, :] - cv2.integral(h)[:-1, :]      # สะสมไปตามแนวนอน
    colsum = (iv[gh:, :] - iv[:-gh, :]) / gh
    rowsum = (ih[:, gw:] - ih[:, :-gw]) / gw
    ny, nx = H - gh, W - gw
    tot = np.zeros((ny, nx), np.float32)
    for i in range(COLS + 1):
        o = int(round(i * p))
        if o + nx > colsum.shape[1]:
            o = colsum.shape[1] - nx
        tot += np.minimum(colsum[:ny, o:o + nx], .8) / (COLS + 1)
    for j in range(ROWS + 1):
        o = int(round(j * p))
        if o + ny > rowsum.shape[0]:
            o = rowsum.shape[0] - ny
        tot += np.minimum(rowsum[o:o + ny, :nx], .8) / (ROWS + 1)
    return tot


def find_grid(img, screen_h=None, near=None, min_score=0.45):
    """คืน Grid หรือ None ถ้าไม่ได้เปิดหน้าของสนองบรรณาการอยู่
    near = ตำแหน่งที่เคยเจอ จะลองตรงนั้นก่อนเพื่อความเร็ว"""
    if near is not None:
        m = int(near.pitch * 1.3)
        x0, y0 = max(0, int(near.x) - m), max(0, int(near.y) - m)
        x1 = min(img.shape[1], int(near.x + COLS * near.pitch) + m)
        y1 = min(img.shape[0], int(near.y + ROWS * near.pitch) + m)
        g = _search(img[y0:y1, x0:x1], [near.pitch])
        if g and g.score >= min_score:
            return Grid(g.x + x0, g.y + y0, g.pitch, g.score)
    base = (screen_h or img.shape[0]) * CELL_PER_HEIGHT
    for ps in ([base], [base * f for f in np.linspace(.97, 1.03, 13)]):
        g = _search(img, ps)
        if g and g.score >= min_score:
            return g
    return None


def still_there(img, g):
    """ตารางยังอยู่ที่เดิมไหม ใช้ตอนรู้ตำแหน่งแน่แล้วแต่มีอะไรบังเส้นบางส่วน"""
    return _valid_cells(img, g.x, g.y, g.pitch) >= .45


def _search(img, pitches):
    # ขั้นหยาบ: ให้ช่องกว้างราว 36 พิกเซล
    f = min(1.0, 36 / pitches[0])
    v, h = _line_maps(img)
    if f < 1:
        # ใช้ค่ามากสุดก่อนย่อ เส้นบางจะได้ไม่หาย
        k = np.ones((int(np.ceil(1 / f)),) * 2, np.uint8)
        vs = cv2.resize(cv2.dilate(v, k), None, fx=f, fy=f, interpolation=cv2.INTER_NEAREST)
        hs = cv2.resize(cv2.dilate(h, k), None, fx=f, fy=f, interpolation=cv2.INTER_NEAREST)
    else:
        vs, hs = v, h
    best = None
    for p in pitches:
        m = _score_map(vs, hs, p * f)
        if m is None:
            continue
        _, s, _, (x, y) = cv2.minMaxLoc(m)
        if best is None or s > best[0]:
            best = (s, x / f, y / f, p)
    if best is None:
        return None
    # ขั้นละเอียด: หาเส้นจริงทีละเส้น แล้ว fit เส้นตรง
    _, x, y, p = best
    xs = _refine(v, x, y, p, COLS, ROWS, 1)
    ys = _refine(h, x, y, p, ROWS, COLS, 0)
    if xs is None or ys is None:
        return None
    (x, px, sx), (y, py, sy) = xs, ys
    if abs(px - py) > .03 * p:
        return None
    p = (px + py) / 2
    # เส้นขอบกรอบหน้าต่างอาจหลอกให้เลื่อนไปหนึ่งช่อง เช็คว่าข้างในแต่ละช่องเป็นช่องของเกมจริง
    good = {}
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            good[dx, dy] = _valid_cells(img, x + dx * p, y + dy * p, p)
    dx, dy = max(good, key=lambda k: (good[k], -abs(k[0]) - abs(k[1])))
    if good[dx, dy] < .6:
        return None
    return Grid(float(x + dx * p), float(y + dy * p), float(p), float((sx + sy) / 2))


def _bg_mask(img):
    """พิกเซลที่เป็นพื้นช่อง: ว่าง (เทาเกือบดำ), มีของ (น้ำเงินเข้ม), ใช้ไม่ได้ (แดงเข้ม)"""
    a = img.astype(np.int16)
    b, g, r = a[..., 0], a[..., 1], a[..., 2]
    # ช่วงกว้างพอสำหรับคนที่เร่ง brightness หรือเปิด HDR
    empty = (a.max(2) <= 62) & (a.max(2) - a.min(2) <= 5)
    hi = np.maximum(g, r)
    blue = (b >= 14) & (b <= 120) & (hi * 2 <= b) & (b - hi >= 10)
    hi = np.maximum(g, b)
    red = (r >= 14) & (r <= 120) & (hi * 3 <= r) & (r - hi >= 10)
    return empty, blue, red


# ลายดอกจางๆ ของช่องว่างในหน้า Ritual (ย่อเหลือ 16x16) ใช้ยืนยันว่าตารางวางตรงช่องจริง
_EMPTY = np.array([[int(ch) for ch in row] for row in (
    "9888898888988889 3011000000001103 4011011221101104 4111121111211114 3111211111121113 4012311111132104 "
    "4111111221111114 4111112222111114 4110122222210114 4111112222111114 4011011221101104 4012321111232104 "
    "4011211111121104 4111111111111114 4111111111111114 4011000000001104").split()], np.float32)
_EMPTY = np.minimum(_EMPTY, 3)
_EMPTY = (_EMPTY - _EMPTY.mean()) / _EMPTY.std()


def _valid_cells(img, x, y, p):
    """สัดส่วนช่องที่ดูเป็นช่องของเกมจริง (0-1) โดยเน้นแถวและคอลัมน์ริม"""
    if x < -p * .1 or y < -p * .1 or x + COLS * p > img.shape[1] + p * .1 or y + ROWS * p > img.shape[0] + p * .1:
        return 0.0
    s = 16
    k = s / p
    A = np.array([[k, 0, -x * k], [0, k, -y * k]], np.float32)
    size = (COLS * s, ROWS * s)
    _, b, r = _bg_mask(cv2.warpAffine(img, A, size, flags=cv2.INTER_NEAREST))
    n = max(1, int(round(p / s)))
    q = cv2.warpAffine(cv2.blur(img, (n, n)), A, size, flags=cv2.INTER_LINEAR).max(2).astype(np.float32)
    cells = lambda m: m.reshape(ROWS, s, COLS, s).transpose(0, 2, 1, 3)
    has_item = np.maximum(cells(b)[..., 2:-2, 2:-2].mean((2, 3)), cells(r)[..., 2:-2, 2:-2].mean((2, 3))) > .15
    c = cells(q)
    c = np.minimum(c, 2 * np.median(c, (2, 3), keepdims=True) + 1)
    c = c - c.mean((2, 3), keepdims=True)
    ncc = (c * _EMPTY).mean((2, 3)) / (c.std((2, 3)) + .3)
    ok = has_item | (ncc > .45)
    edge = np.mean([ok[:, 0].mean(), ok[:, -1].mean(), ok[0].mean(), ok[-1].mean()])
    return float(ok.mean() * .5 + edge * .5)


def _refine(m, x, y, p, n, other, axis):
    H, W = m.shape
    if axis == 1:
        a, b = max(0, int(y)), min(H, int(y + other * p))
        prof, start = m[a:b, :].mean(0), x
    else:
        a, b = max(0, int(x)), min(W, int(x + other * p))
        prof, start = m[:, a:b].mean(1), y
    r = max(3, int(p * .07))
    idx, pos, val = [], [], []
    for i in range(n + 1):
        c = int(round(start + i * p))
        lo, hi = max(0, c - r), min(len(prof), c + r + 1)
        if hi - lo < 3:
            continue
        w = prof[lo:hi]
        k = int(w.argmax())
        val.append(min(1.0, float(w[max(0, k - 1):k + 2].sum())))
        if w[k] > .05:
            ww = w[max(0, k - 1):k + 2]
            idx.append(i)
            pos.append(lo + max(0, k - 1) + float((ww * np.arange(len(ww))).sum() / ww.sum()))
    if len(idx) < n * .6:
        return None
    idx, pos = np.array(idx, float), np.array(pos)
    k, c = np.polyfit(idx, pos, 1)
    ok = np.abs(pos - (k * idx + c)) < max(1.5, .02 * p)
    if ok.sum() < n * .6:
        return None
    k, c = np.polyfit(idx[ok], pos[ok], 1)
    return c, k, float(np.mean(val)) * ok.sum() / (n + 1)


# ---------- เทียบไอคอน ----------
def _weights(w, h, alpha):
    W = .25 + .75 * alpha
    e = 3
    W[:e], W[-e:], W[:, :e], W[:, -e:] = 0, 0, 0, 0
    W[:15, :9] = 0                         # เลขจำนวนมุมซ้ายบน
    W[-13:, -13:] = 0                      # ตราที่จองไว้มุมขวาล่าง
    if w * h > 1:                          # มุมส้มของ unique
        W[:9, :9] = 0
    return W


def _soft(im):
    """เบลอเล็กน้อยทั้งสองฝั่ง ให้ทนต่อการเยื้องไม่ถึงพิกเซล"""
    return cv2.GaussianBlur(im, (3, 3), SOFT)


def _place(im, W, H, scale):
    """ย่อไอคอนให้เท่าที่เกมวาดจริง (วัดจากภาพในเกม: omen/currency ~97% ของช่อง, unique ~99%)"""
    im = im.astype(np.float32)
    im[..., :3] *= im[..., 3:] / 255       # คูณ alpha ก่อนย่อ ขอบจะได้ไม่เพี้ยน
    n = 4                                  # วางที่ความละเอียด 4 เท่าก่อน แล้วค่อยเฉลี่ยลง
    w, h = n * W, n * H
    kx, ky = scale * w / im.shape[1], scale * h / im.shape[0]
    A = np.array([[kx, 0, w * (1 - scale) / 2 + kx / 2 - .5], [0, ky, h * (1 - scale) / 2 + ky / 2 - .5]], np.float32)
    q = cv2.resize(cv2.warpAffine(im, A, (w, h), flags=cv2.INTER_LINEAR), (W, H), interpolation=cv2.INTER_AREA)
    q[..., :3] /= np.maximum(q[..., 3:] / 255, 1e-3)
    return np.clip(q, 0, 255)


def pool(X, w, h):
    """เฉลี่ยทีละ 2x2 พิกเซล"""
    q = X.reshape(len(X), h * S // 2, 2, w * S // 2, 2, 3)
    return q.mean((2, 4), dtype=np.float32).reshape(len(X), -1)


def to_gray(X):
    q = X.reshape(len(X), -1, 3)
    return np.repeat((q @ np.array([.114, .587, .299], np.float32))[..., None], 3, 2).reshape(len(X), -1)


class Matcher:
    def __init__(self, items):
        """items: [{name, w, h, image(BGRA)}]"""
        groups = {}
        for it in items:
            groups.setdefault((it["w"], it["h"]), []).append(it)
        self.sets = {}
        for (w, h), its in groups.items():
            R, M = [], []
            for it in its:
                im = _place(it["image"], w * S, h * S, .99 if it.get("unique") else .97)
                a = im[..., 3:] / 255
                R.append(_soft(im[..., :3] * a + np.array(BG, np.float32) * (1 - a)).ravel())
                M.append(np.repeat(_weights(w, h, a[..., 0])[..., None], 3, 2).ravel())
            R, M = np.array(R, np.float32) / 255, np.array(M, np.float32)
            M /= M.sum(1, keepdims=True)
            nm = [i["name"] for i in its]
            r, m = pool(R, w, h), pool(M, w, h)          # ชุดย่อครึ่ง ใช้คัดตัวที่มีลุ้นก่อน เร็วกว่าราว 4 เท่า
            m /= m.sum(1, keepdims=True)
            self.sets[w, h] = (self._prep(nm, R, M), self._prep(nm, to_gray(R), M),
                               self._prep(nm, r, m), self._prep(nm, to_gray(r), m))

    @staticmethod
    def _prep(names, R, M):
        mu = (M * R).sum(1)
        var = (M * R * R).sum(1) - mu ** 2
        return names, (M * R).T, M.T, mu, np.sqrt(np.maximum(var, 1e-6))

    def refs(self, size, kind=0, only=None):
        """เมทริกซ์ของไอคอนอ้างอิง  kind: 0 สี, 1 ขาวดำ, 2 สีย่อครึ่ง, 3 ขาวดำย่อครึ่ง  only = เอาเฉพาะลำดับเหล่านี้"""
        _, MR, M, mu, sd = self.sets[size][kind]
        return (MR, M, mu, sd) if only is None else (MR[:, only], M[:, only], mu[only], sd[only])


def score(X, refs):
    """X: (n, px) → (n, refs) สหสัมพันธ์ถ่วงน้ำหนัก"""
    MR, M, mu, sd = refs
    mx = X @ M
    vx = (X * X) @ M - mx ** 2
    return (X @ MR - mx * mu) / (np.sqrt(np.maximum(vx, 1e-5)) * sd)


def occupied(small):
    """ช่องไหนมีของ และช่องไหนเป็นภาพขาวดำ (เกมวาดของที่บรรณาการไม่พอเป็นสีเทา)"""
    occ = np.zeros((ROWS, COLS), bool)
    gray = np.zeros((ROWS, COLS), bool)
    _, blue, red = _bg_mask(small)
    for r in range(ROWS):
        for c in range(COLS):
            sl = np.s_[r * S + 4:(r + 1) * S - 4, c * S + 4:(c + 1) * S - 4]
            t = small[sl].astype(int)
            mx, chroma = t.max(2), t.max(2) - t.min(2)
            lit = mx > 40
            occ[r, c] = (blue[sl] | red[sl]).mean() > .15 or lit.mean() > .10
            core = lit[:, :-9] if c >= 0 else lit
            gray[r, c] = core.sum() > 20 and (chroma[:, :-9][core] > .22 * mx[:, :-9][core]).mean() < .12
    return occ, gray


def _deferred(cell):
    """ของที่กดจองไว้มีกรอบสีทอง (หรือแดงถ้าบรรณาการไม่พอ) ครบสี่ด้าน กับตราทองมุมขวาล่าง"""
    hsv = cv2.cvtColor(cell, cv2.COLOR_BGR2HSV).astype(int)
    gold = (hsv[..., 0] >= 12) & (hsv[..., 0] <= 32) & (hsv[..., 1] > 90) & (hsv[..., 2] > 70)
    red = ((hsv[..., 0] <= 6) | (hsv[..., 0] >= 174)) & (hsv[..., 1] > 120) & (hsv[..., 2] > 50)
    side = 0
    for m in (gold, red):
        n = [m[:4].max(0).mean(), m[-4:].max(0).mean(), m[:, :4].max(1).mean(), m[:, -4:].max(1).mean()]
        side = max(side, sorted(n)[1])       # ยอมให้ด้านหนึ่งโดนบัง
    return bool(side > .6 and gold[-13:-2, -13:-2].mean() > .2)


def check_item(img, grid, hit):
    """ดูช่องเดียวที่เพิ่งคลิก: "deferred" ผ่อนแล้ว, "open" ยังไม่ผ่อน, "gone" ของหายไป (ซื้อแล้ว)"""
    x, y, w, h = grid.rect(hit.col, hit.row, hit.w, hit.h)
    cut = img[max(0, round(y)):round(y + h), max(0, round(x)):round(x + w)]
    cell = cv2.resize(cut, (hit.w * S, hit.h * S), interpolation=cv2.INTER_AREA)
    if _deferred(cell):
        return "deferred"
    _, blue, red = _bg_mask(cell)
    core = cell[4:-4, 4:-4].max(2)
    return "gone" if (blue | red).mean() < .05 and (core > 40).mean() < .05 else "open"


def scan(img, grid, matcher, ok=0.78, sure_gap=0.03):
    """คืนรายการ Hit ของทุกชิ้นในตาราง"""
    pad = 2
    m = int(grid.pitch)                    # ทำงานเฉพาะบริเวณตาราง จอ 4K จะได้ไม่ช้า
    x0, y0 = max(0, int(grid.x) - m), max(0, int(grid.y) - m)
    img = img[y0:int(grid.y + ROWS * grid.pitch) + m, x0:int(grid.x + COLS * grid.pitch) + m]
    grid = Grid(grid.x - x0, grid.y - y0, grid.pitch)
    k = S / grid.pitch
    A = np.array([[k, 0, pad - grid.x * k], [0, k, pad - grid.y * k]], np.float32)
    # ย่อแบบเฉลี่ยก่อน กันภาพแตก
    f = max(1, int(round(grid.pitch / S)))
    src = cv2.blur(img, (f, f)) if f > 1 else img
    big = cv2.warpAffine(src, A, (COLS * S + 2 * pad, ROWS * S + 2 * pad), flags=cv2.INTER_LINEAR)
    occ, gry = occupied(big[pad:-pad, pad:-pad])
    raw = big.copy()
    big[_bg_mask(big)[2]] = BG             # พื้นแดง (ใช้ไม่ได้) → น้ำเงิน จะได้เทียบกับชุดเดียวกัน
    fl = _soft(big).astype(np.float32) / 255
    cands = []
    shifts = [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)]
    for (w, h), ((names, *_), *_g) in matcher.sets.items():
        cells = [(c, r) for r in range(ROWS - h + 1) for c in range(COLS - w + 1)
                 if occ[r:r + h, c:c + w].mean() >= .75 and occ[r:r + h, c:c + w].any()]
        if not cells:
            continue
        isg = np.array([gry[r:r + h, c:c + w].mean() > .6 for c, r in cells])

        def cut(dx, dy):
            return np.array([fl[r * S + pad + dy:(r + h) * S + pad + dy,
                                c * S + pad + dx:(c + w) * S + pad + dx].ravel() for c, r in cells])

        def rate(X, color, gray):
            sc = score(X, color)
            if isg.any():
                sc[isg] = score(to_gray(X[isg]), gray)
            return sc
        # รอบแรกเทียบทุกตัวด้วยภาพย่อ แล้วเทียบละเอียดพร้อมลองเยื้องทีละพิกเซลเฉพาะตัวที่มีลุ้น
        size = (w, h)
        rough = rate(pool(cut(0, 0), w, h), matcher.refs(size, 2), matcher.refs(size, 3))
        hope = rough.max(1) > .5                         # ช่องที่ไม่ใกล้เคียงขนาดนี้เลย ข้ามไป
        cells, isg, rough = [c for c, k in zip(cells, hope) if k], isg[hope], rough[hope]
        if not cells:
            continue
        top = np.unique(np.argpartition(-rough, min(11, rough.shape[1] - 1), axis=1)[:, :12])
        color, gray = matcher.refs(size, 0, top), matcher.refs(size, 1, top)
        fine = np.max([rate(cut(dx, dy), color, gray) for dx, dy in shifts], axis=0)
        best = np.full(rough.shape, -1, np.float32)
        best[:, top] = fine
        for (c, r), row in zip(cells, best):
            o = np.argsort(-row)[:14]
            if row[o[0]] < ok:
                continue
            nm = [names[i] for i in o if row[i] >= row[o[0]] - sure_gap]
            cands.append(Hit(c, r, w, h, float(row[o[0]]), list(dict.fromkeys(nm))))
    # เลือกชิ้นที่ไม่ทับกัน ชิ้นใหญ่ที่ตรงได้เปรียบเล็กน้อย
    cands.sort(key=lambda x: -(x.score + .02 * min(x.w * x.h, 4)))
    used = np.zeros_like(occ)
    out = []
    for x in cands:
        sl = np.s_[x.row:x.row + x.h, x.col:x.col + x.w]
        if used[sl].any():
            continue
        used[sl] = True
        out.append(x)
    for x in out:
        x.deferred = _deferred(raw[pad + x.row * S:pad + (x.row + x.h) * S, pad + x.col * S:pad + (x.col + x.w) * S])
    # ช่องที่มีของแต่ไม่รู้จัก
    n, lab, st, _ = cv2.connectedComponentsWithStats((occ & ~used).astype(np.uint8), connectivity=4)
    for i in range(1, n):
        c, r, w, h, area = st[i]
        if area == w * h and w <= 2 and h <= 4:
            out.append(Hit(int(c), int(r), int(w), int(h), 0.0, [], True))
        else:
            out += [Hit(int(cc), int(rr), 1, 1, 0.0, [], True) for rr, cc in np.argwhere(lab == i)]
    out.sort(key=lambda x: (x.row, x.col))
    return out
