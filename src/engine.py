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
    state: str = "new"                          # new, kept, last, done ดู defer_state

    @property
    def deferred(self):
        return self.state != "new"


# ---------- หาตาราง ----------
# ลายดอกจางๆ ของช่องว่างในหน้า Ritual ย่อเหลือ 24x24 (0-f) ใช้แต่ "รูปร่าง" ของลาย ไม่ใช้ความสว่าง
# จึงไม่สนว่าเครื่องนั้นปรับ brightness, gamma หรือสีไว้เท่าไร
C = 24
_FLOWER = np.array([[int(ch, 16) for ch in row] for row in (
    "ffffffffffffffffffffffff f00224222202222222262008 f24292942449b66226464428 f4466042b9bffd996422b448 "
    "f2b92446bd9004d9b2446968 f426bb4dd402420db6bb9426 f2b4b94dd0699626da9b6926 f2449fffb2699944dffd4646 "
    "f229bffff49bb96dfffdb425 f26bb42246bbb9962229b926 f4496066bbbbbbbb9620b648 f46b0469bdbbbbdbb6609668 "
    "f44d069bbbddddbbb9929468 f26926999bddddbb9992b458 f094b29699bddd999644b648 f046d922469bb964424f4608 "
    "f2469bfff96bb96dfff66425 f24449bbf669b966fd942628 f264664df6699969fd466428 f449bb49fb44644fb39bb448 "
    "f29d9b649bb99bd66299dd26 f224d496466996664b44b425 f02292642244444244494408 f22424444222222242242209 "
).split()], np.float32)
_UNIT = (_FLOWER - _FLOWER.mean()) / _FLOWER.std()


def _bg_mask(img):
    """พิกเซลที่เป็นพื้นหลังไอเทม: น้ำเงินเข้ม หรือแดงเข้ม (ใช้ไม่ได้) ดูจากสัดส่วนสี ไม่ใช่ค่าความสว่าง"""
    a = img.astype(np.int16)
    if a.size > 3000:                                    # จอที่สีดำไม่ดำสนิท (HDR, ปรับ brightness สูง) หักระดับดำออก
        a = np.maximum(a - np.percentile(a.reshape(-1, 3)[::7], 3, axis=0).astype(np.int16), 0)
    b, g, r = a[..., 0], a[..., 1], a[..., 2]
    hi = np.maximum(g, r)
    blue = (b >= 5) & (b <= 130) & (hi * 2 <= b + 4) & (b - hi >= 4)
    hi = np.maximum(g, b)
    red = (r >= 8) & (r <= 130) & (hi * 5 <= r * 2) & (r - hi >= 6)
    return blue, red


def _cells(img, g, s):
    """ตัดตารางออกมาให้ช่องละ s พิกเซล คืน (ขาวดำ, สี) รูปทรง (ROWS, COLS, s, s[, 3])"""
    k = s / g.pitch
    A = np.array([[k, 0, -g.x * k + k / 2 - .5], [0, k, -g.y * k + k / 2 - .5]], np.float32)
    n = max(1, int(round(g.pitch / s)))
    q = cv2.warpAffine(cv2.blur(img, (n, n)), A, (COLS * s, ROWS * s), flags=cv2.INTER_LINEAR)
    return (cv2.cvtColor(q, cv2.COLOR_BGR2GRAY).reshape(ROWS, s, COLS, s).transpose(0, 2, 1, 3),
            q.reshape(ROWS, s, COLS, s, 3).transpose(0, 2, 1, 3, 4))


def _look(img, g):
    """(ความเหมือนช่องว่าง -1..1, สัดส่วนพื้นไอเทม 0..1) ของทุกช่อง"""
    m = int(g.pitch)
    x0, y0 = max(0, int(g.x) - m), max(0, int(g.y) - m)
    cut = img[y0:int(g.y + ROWS * g.pitch) + m, x0:int(g.x + COLS * g.pitch) + m]
    gray, col = _cells(cut, Grid(g.x - x0, g.y - y0, g.pitch), C)
    q = gray.astype(np.float32)
    q = np.minimum(q, np.percentile(q, 88, (2, 3), keepdims=True))     # เส้นขอบไม่ให้มีน้ำหนักเกินลาย
    q -= q.mean((2, 3), keepdims=True)
    like = (q * _UNIT).mean((2, 3)) / (q.std((2, 3)) + .25)
    blue, red = _bg_mask(col)
    back = np.maximum(blue[:, :, 3:-3, 3:-3].mean((2, 3)), red[:, :, 3:-3, 3:-3].mean((2, 3)))
    return like, back


def _valid(img, g):
    """สัดส่วนช่องที่เป็นช่องของเกมจริง โดยเน้นแถวและคอลัมน์ริม เพราะวางเลื่อนหนึ่งช่องจะเห็นที่ริม"""
    p = g.pitch
    if g.x < -p * .1 or g.y < -p * .1 or g.x + COLS * p > img.shape[1] + p * .1 or g.y + ROWS * p > img.shape[0] + p * .1:
        return 0.0, 0
    like, back = _look(img, g)
    ok = (like > .45) | (back > .12)
    edge = np.mean([ok[:, 0].mean(), ok[:, -1].mean(), ok[0].mean(), ok[-1].mean()])
    return float(ok.mean() * .5 + edge * .5), int((like > .5).sum())


def still_there(img, g):
    """ตารางยังอยู่ที่เดิมไหม ใช้ตอนรู้ตำแหน่งแน่แล้ว"""
    return _valid(img, g)[0] >= .45


def _at_scale(gray, pitch):
    """หาตำแหน่งตารางเมื่อช่องกว้างราว pitch พิกเซล คืน (คะแนน, Grid)"""
    f = C / pitch
    size = (int(round(gray.shape[1] * f)), int(round(gray.shape[0] * f)))
    if size[0] < COLS * C or size[1] < ROWS * C:
        return 0.0, None
    q = cv2.resize(gray, size, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_LINEAR)
    m = cv2.matchTemplate(q, _FLOWER.astype(np.uint8) * 10, cv2.TM_CCOEFF_NORMED)
    # ช่องว่างหนึ่งช่องคือหนึ่งยอด รวมคะแนนของ 12x10 ตำแหน่งที่ห่างกันพอดีช่อง (ยอมเพี้ยนได้ 1 พิกเซล)
    peak = np.clip(cv2.dilate(m, np.ones((3, 3))) - .35, 0, .4)
    H, W = peak.shape
    nx, ny = W - (COLS - 1) * C, H - (ROWS - 1) * C
    if nx < 1 or ny < 1:
        return 0.0, None
    row = sum(peak[:, i * C:i * C + nx] for i in range(COLS))
    tot = sum(row[j * C:j * C + ny] for j in range(ROWS))
    _, s, _, (x, y) = cv2.minMaxLoc(tot)
    # หาตำแหน่งละเอียดจากยอดของทุกช่องว่าง แล้ว fit เส้นตรง
    C_, R_, X_, Y_ = [], [], [], []
    for j in range(ROWS):
        for i in range(COLS):
            cx, cy = x + i * C, y + j * C
            x0, y0 = max(0, cx - 3), max(0, cy - 3)
            w = m[y0:cy + 4, x0:cx + 4]
            _, v, _, (u, t) = cv2.minMaxLoc(w)
            if v < .5:
                continue
            dx = dy = 0.0
            if 0 < u < w.shape[1] - 1:
                a, b, c = w[t, u - 1:u + 2]
                dx = float((a - c) / (2 * (a - 2 * b + c) - 1e-9))
            if 0 < t < w.shape[0] - 1:
                a, b, c = w[t - 1:t + 2, u]
                dy = float((a - c) / (2 * (a - 2 * b + c) - 1e-9))
            C_.append(i), R_.append(j), X_.append(x0 + u + dx), Y_.append(y0 + t + dy)
    if len(C_) < 8 or len(set(C_)) < 2 or len(set(R_)) < 2:
        return 0.0, None
    # x = gx + p*คอลัมน์, y = gy + p*แถว ใช้ p ตัวเดียวกัน
    n = len(C_)
    A = np.zeros((2 * n, 3))
    A[:n, 0], A[:n, 2], A[n:, 1], A[n:, 2] = 1, C_, 1, R_
    v = np.array(X_ + Y_)
    keep = np.ones(2 * n, bool)
    for _ in range(3):
        sol = np.linalg.lstsq(A[keep], v[keep], rcond=None)[0]
        err = np.abs(A @ sol - v)
        keep = err < max(.6, 2.5 * np.median(err))
    k, ky = gray.shape[1] / size[0], gray.shape[0] / size[1]     # สเกลจริงหลังปัดขนาดเป็นจำนวนเต็ม
    return float(s), Grid(float(sol[0] * k + k / 2 - .5), float(sol[1] * ky + ky / 2 - .5), float(sol[2] * k))


def _settle(img, g):
    """ลองเลื่อนทีละหนึ่งช่องรอบๆ เลือกตำแหน่งที่ทุกช่องริมเป็นช่องจริง"""
    best = None
    for dy in (-2, -1, 0, 1, 2):
        for dx in (-3, -2, -1, 0, 1, 2, 3):
            t = Grid(g.x + dx * g.pitch, g.y + dy * g.pitch, g.pitch)
            v, n = _valid(img, t)
            key = (round(v, 3), -abs(dx) - abs(dy))
            if best is None or key > best[0]:
                best = key, t, v, n
    _, t, v, n = best
    t.score = v
    return t if v >= .72 and n >= 8 else None


def find_grid(img, screen_h=None, near=None, wide=True):
    """คืน Grid หรือ None ถ้าไม่ได้เปิดหน้าของสนองบรรณาการอยู่
    near = ตำแหน่งที่เคยเจอ ลองตรงนั้นก่อน   wide = ลองขนาด UI อื่นด้วย (จอ 16:10, 4:3 หรือภาพที่ถูกย่อ)"""
    if near is not None:
        v, n = _valid(img, near)
        if v >= .8 and (n >= 8 or v >= .9):
            return Grid(near.x, near.y, near.pitch, v)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    base = (screen_h or img.shape[0]) * CELL_PER_HEIGHT
    first = [near.pitch] if near is not None else []
    first += [base, img.shape[1] * 9 / 16 * CELL_PER_HEIGHT]       # UI ตามความสูงจอ หรือตามความกว้าง
    tried = []

    def attempt(pitches, need):
        got = []
        for p in pitches:
            if p < 20 or any(abs(p / t - 1) < .004 for t in tried):
                continue
            tried.append(p)
            s, g = _at_scale(gray, p)
            if g and s >= need and abs(g.pitch / p - 1) < .05:
                got.append((s, g))
        for s, g in sorted(got, key=lambda x: -x[0])[:3]:
            g = _settle(img, g)
            if g:
                return g
        return None
    g = attempt(first, 2)
    if g or not wide:
        return g
    return attempt([base * 1.02 ** i for i in range(-28, 13)], 2)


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


def shapes(im, w, h):
    """ไอเทมบางชนิดช่องใหญ่กว่ารูป เช่น focus ช่อง 2x3 แต่รูปเป็น 2x2 ห้ามยืดรูปให้เต็มช่อง
    คืน [(w, h, คงสัดส่วนไหม)] ที่ต้องเตรียมไว้เทียบ"""
    ih, iw = im.shape[:2]
    if abs(iw / ih / (w / h) - 1) <= .06:
        return [(w, h, False)]
    k = min(w / iw, h / ih)                # จำนวนช่องต่อพิกเซลเมื่อย่อให้พอดีโดยไม่เสียสัดส่วน
    own = max(1, round(iw * k)), max(1, round(ih * k))
    return [(w, h, True), (w, h, False)] + ([(*own, False)] if own != (w, h) else [])


def _place(im, W, H, scale, keep=False):
    """ย่อไอคอนให้เท่าที่เกมวาดจริง (วัดจากภาพในเกม: omen/currency ~97% ของช่อง, unique ~99%)"""
    im = im.astype(np.float32)
    im[..., :3] *= im[..., 3:] / 255       # คูณ alpha ก่อนย่อ ขอบจะได้ไม่เพี้ยน
    n = 4                                  # วางที่ความละเอียด 4 เท่าก่อน แล้วค่อยเฉลี่ยลง
    w, h = n * W, n * H
    kx, ky = scale * w / im.shape[1], scale * h / im.shape[0]
    if keep:                               # วางกลางช่องตามสัดส่วนจริง
        kx = ky = min(kx, ky)
    A = np.array([[kx, 0, (w - kx * im.shape[1]) / 2 + kx / 2 - .5],
                  [0, ky, (h - ky * im.shape[0]) / 2 + ky / 2 - .5]], np.float32)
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
            for w, h, keep in shapes(it["image"], it["w"], it["h"]):
                groups.setdefault((w, h), []).append({**it, "keep": keep})
        self.sets = {}
        for (w, h), its in groups.items():
            R, M = [], []
            for it in its:
                im = _place(it["image"], w * S, h * S, .99 if it.get("unique") else .97, it["keep"])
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


def occupied(img, grid, small):
    """ช่องไหนมีของ (ไม่เหมือนช่องว่าง) และช่องไหนเป็นภาพขาวดำ (เกมวาดของที่บรรณาการไม่พอเป็นสีเทา)"""
    like, back = _look(img, grid)
    occ = (back > .12) | (like < .4)
    gray = np.zeros((ROWS, COLS), bool)
    t = small.reshape(ROWS, S, COLS, S, 3).transpose(0, 2, 1, 3, 4)[:, :, 4:-4, 4:-13].astype(int)
    mx = t.max(4)
    chroma = mx - t.min(4)
    lit = mx > np.maximum(40, np.percentile(mx, 40, (2, 3), keepdims=True))
    n = lit.sum((2, 3))
    gray = (n > 20) & (((chroma > .22 * mx) & lit).sum((2, 3)) < .12 * np.maximum(n, 1))
    return occ, gray


def defer_state(img, grid, hit):
    """สถานะการผ่อน อ่านจากกรอบที่เกมวาดรอบไอเทม
    new  ไม่มีกรอบ: ของใหม่ ไม่ซื้อหรือผ่อนก่อนสุ่มใหม่/ออกแมพ = หาย
    kept กรอบทอง: เคยผ่อนแล้วกลับมา ยังไม่หายรอบนี้
    last กรอบแดง: เคยผ่อนแล้ว แต่เป็นโอกาสสุดท้าย ไม่ผ่อนซ้ำ = หาย
    done กรอบเทา ภาพซีด: ผ่อนไปแล้วในรอบนี้"""
    n = 64
    x, y, w, h = grid.rect(hit.col, hit.row, hit.w, hit.h)
    cut = img[max(0, round(y)):round(y + h), max(0, round(x)):round(x + w)]
    if min(cut.shape[:2]) < 8:
        return "new"
    q = cv2.resize(cut, (hit.w * n, hit.h * n), interpolation=cv2.INTER_AREA if grid.pitch > n else cv2.INTER_LINEAR)
    q = q.astype(np.int16)
    t = q.transpose(1, 0, 2)
    seen = {"kept": 0, "last": 0, "done": 0}
    # กรอบเป็นเส้นตรงยาวสีเดียวทั้งด้าน จึงดูค่ากลางของทั้งเส้น จุดสีที่กระจายอยู่ในตัวไอเทมจะไม่มีผล
    for side in (q[:, 18:], q[::-1, :-22], t[:, 18:], t[::-1, :-22]):       # เว้นมุมที่มีเลขจำนวนกับตรา
        rows = np.median(side[1:8], axis=1)
        for name, test in _FRAME.items():
            if any(test(*row) for row in rows):
                seen[name] += 1
                break
    name = max(seen, key=seen.get)
    return name if seen[name] >= 3 else "new"            # ยอมให้ด้านหนึ่งโดนบัง


# สีของเส้นกรอบ ดูเป็นสัดส่วน จะได้ไม่ขึ้นกับความสว่างจอ
_FRAME = {
    "last": lambda b, g, r: r >= 42 and g <= .38 * r and b <= .38 * r,
    "kept": lambda b, g, r: r >= 42 and .45 * r <= g <= 1.1 * r and b <= .68 * g,
    "done": lambda b, g, r: min(b, g, r) >= 40 and abs(g - r) <= .12 * g and .95 * g <= b <= 1.5 * g,
}


def check_item(img, grid, hit):
    """ดูช่องเดียวที่เพิ่งคลิก: คืนสถานะการผ่อน หรือ "gone" ถ้าของหายไป (ซื้อแล้ว)"""
    like = _look(img, grid)[0][hit.row:hit.row + hit.h, hit.col:hit.col + hit.w]
    return "gone" if like.min() > .5 else defer_state(img, grid, hit)


def _red_ground(big, pad):
    """พิกเซลพื้นแดงของช่องที่ใช้ไม่ได้ พื้นจริงเป็นสีเรียบและไม่มีน้ำเงินปน ต่างจากไอเทมที่ตัวเองเป็นสีแดง"""
    out = np.zeros(big.shape[:2], bool)
    blue, red = _bg_mask(big)
    for r in range(ROWS):
        for c in range(COLS):
            sl = np.s_[pad + r * S:pad + (r + 1) * S, pad + c * S:pad + (c + 1) * S]
            m = red[sl]
            if m.mean() < .12 or blue[sl].mean() > .03:
                continue
            v = big[sl][..., 2][m].astype(np.float32)
            if v.std() < .22 * v.mean():
                out[sl] = m
    return out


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
    occ, gry = occupied(img, grid, big[pad:-pad, pad:-pad])
    big[_red_ground(big, pad)] = BG       # พื้นแดง (ใช้ไม่ได้) → น้ำเงิน จะได้เทียบกับชุดเดียวกัน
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
            rival = next((row[i] for i in o[1:] if names[i] != names[o[0]]), 1)    # ชื่อเดียวกันมีได้หลายรูป
            clear = row[o[0]] >= .64 and row[o[0]] - rival >= .1    # โดนบังบางส่วนแต่ไม่มีตัวอื่นใกล้เคียง
            if row[o[0]] < ok and not clear:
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
    # ช่องที่มีของแต่ไม่รู้จัก
    n, lab, st, _ = cv2.connectedComponentsWithStats((occ & ~used).astype(np.uint8), connectivity=4)
    for i in range(1, n):
        c, r, w, h, area = st[i]
        if area == w * h and w <= 2 and h <= 4:
            out.append(Hit(int(c), int(r), int(w), int(h), 0.0, [], True))
        else:
            out += [Hit(int(cc), int(rr), 1, 1, 0.0, [], True) for rr, cc in np.argwhere(lab == i)]
    for x in out:
        x.state = defer_state(img, grid, x)
    out.sort(key=lambda x: (x.row, x.col))
    return out
