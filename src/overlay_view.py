"""วาดกรอบ ราคา และแถบสรุป ทับหน้า Ritual"""
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QWidget

from engine import COLS, ROWS

# p0-p3 = ขั้นราคาจากถูกไปแพง (เขียว ฟ้า ม่วง ส้ม), belt = เข็มขัด unique, omen = omen ตั้งแต่ขั้น p1
# check = รูปซ้ำ อาจถึงเกณฑ์
COLOR = {"p0": QColor(88, 214, 104), "p1": QColor(52, 172, 255), "p2": QColor(178, 84, 255),
         "p3": QColor(255, 140, 20), "omen": QColor(240, 20, 34), "belt": QColor(255, 64, 196),
         "check": QColor(255, 255, 255), "low": QColor(120, 120, 126), "unknown": QColor(120, 120, 126)}
MX, MT, MB = .6, .6, 1.1            # ขอบเผื่อรอบตาราง หน่วยเป็นช่อง
GOOD = ("belt", "omen", "p0", "p1", "p2", "p3")
PULSE = ("belt", "p3")


def rank(hits, db, cfg):
    """จับคู่ Hit กับราคา แล้วตัดสินระดับ"""
    always = {n.strip().lower() for n in cfg["always_show"] if n.strip()}
    ignore = {n.strip().lower() for n in cfg["ignore"] if n.strip()}
    own = {n.strip().lower(): f for n, f in cfg["item_sounds"] if n.strip()}

    rate = db.data["chaos"]                          # 1 div เท่ากับกี่ chaos
    floor = {"p3": cfg["p3_div"], "p2": cfg["p2_div"], "p1": cfg["p1_div"],
             "p0": cfg["min_chaos"] / rate if rate else cfg["p1_div"]}

    def level(v):
        if v < floor["p0"]:                          # ต่ำกว่าราคาขั้นต่ำ = ไม่แสดงอะไรเลย ไม่ว่าขั้นอื่นตั้งไว้เท่าไร
            return "low"
        return next((t for t in ("p3", "p2", "p1") if v >= floor[t]), "p0")
    out = []
    for h in hits:
        its = [db.by_name[n] for n in h.names if n in db.by_name]
        if not its:
            out.append({"hit": h, "tier": "unknown", "v": None, "name": "", "label": "", "omen": False, "own": None})
            continue
        its.sort(key=lambda i: i["v"])
        main = its[0]
        lo, hi = min(i["lo"] for i in its), max(i["hi"] for i in its)
        if len(its) == 1 and main["hi"] == main["lo"]:
            lo = hi = main["v"]
        names = {i["name"].lower() for i in its}
        tier = level(hi)
        mine = next((own[n] for n in names if n in own), None)
        if names & always:
            tier = "p3"
        elif level(lo) != tier:                      # เช่น Chaos Orb กับ Perfect Chaos Orb ใช้รูปเดียวกัน
            tier = "check" if level(lo) == "low" else level(lo)
        if mine and tier in ("low", "check"):
            tier = "p0"
        omen = main["name"].startswith("Omen of")
        if tier in ("p1", "p2", "p3"):               # ถึงเกณฑ์แล้ว ค่อยแยกหมวดที่มีสีของตัวเอง
            tier = "omen" if omen else "belt" if main["unique"] and (h.w, h.h) == (2, 1) else tier
        if names <= ignore:
            tier = "low"
        wide = hi > lo * 1.5
        label = f"{db.fmt(lo)}–{db.fmt(hi)}" if wide else ("~" if main["thin"] else "") + db.fmt(hi)
        out.append({"hit": h, "tier": tier, "v": lo if wide else hi, "name": main["name"], "label": label,
                    "omen": omen, "own": mine})
    return out


def worth(rows):
    """ของที่ถึงเกณฑ์ เรียงจากแพงสุด"""
    return sorted((r for r in rows if r["tier"] in GOOD), key=lambda r: (r["tier"] != "belt", -r["v"]))


def losing(rows):
    """ของที่จะหายถ้าไม่ผ่อนหรือซื้อก่อนสุ่มใหม่หรือออกแมพ เรียงจากแพงสุด = ลำดับที่ควรใช้แต้มก่อน"""
    return sorted((r for r in rows if r["tier"] in GOOD and r["hit"].state in ("last", "new")),
                  key=lambda r: -r["v"])


def sounds_for(rows, pick=lambda r: None):
    """หนึ่งเสียงต่อหนึ่งชิ้น เรียงจากแพงสุด ไม่เกิน 4 ชิ้น ขั้น p0 มีแต่สี ไม่มีเสียง
    ของที่ค้างข้ามรอบ (กรอบทองของเกม) ไม่ร้องซ้ำ จะได้รู้ว่าเสียงดังเพราะของใหม่
    pick = เสียงเฉพาะชิ้นจากชุดเสียงของโปรแกรม ใช้เมื่อผู้ใช้ไม่ได้ตั้งเสียงของชิ้นนั้นเอง"""
    out = [r["own"] or pick(r) or (r["tier"] if r["tier"] != "p0" else None)
           for r in worth(rows) if not r["hit"].deferred]
    return [s for s in out if s][:4]


def summary(rows):
    return "  •  ".join(f"{r['name']} {r['label']}" for r in worth(rows)) or "ไม่มีของถึงเกณฑ์"


def _alpha(c, a):
    c = QColor(c)
    c.setAlpha(max(0, min(255, int(a))))
    return c


def paint(p, rows, pitch, phase=0.0, font="Leelawadee UI", note="", state=True):
    """ไฮไลต์เฉพาะของที่ถึงเกณฑ์ ชิ้นอื่นไม่แตะเลย
    วาดโดยให้ (0,0) เป็นมุมซ้ายบนของตาราง หน่วยเป็นพิกเซลจอจริง  note = ข้อความใต้ตาราง ขึ้นบรรทัดใหม่ได้
    state = ป้ายมุมขวาบนว่าชิ้นนั้นจะหายหรือรอได้"""
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)

    def text_font(size):
        f = QFont(font)
        f.setPixelSize(max(9, int(round(size))))
        f.setBold(True)
        return f

    def faint(r, txt, size, alpha):
        while QFontMetricsF(text_font(size)).horizontalAdvance(txt) > r.width() and size > pitch * .11:
            size *= .95
        p.setFont(text_font(size))
        d = max(1.0, pitch * .012)
        p.setPen(QColor(0, 0, 0, alpha))
        for dx, dy in ((d, d), (-d, d), (d, -d), (-d, -d)):
            p.drawText(r.translated(dx, dy), Qt.AlignCenter, txt)
        p.setPen(QColor(255, 255, 255, alpha))
        p.drawText(r, Qt.AlignCenter, txt)

    def glow(b, col, reach, power):
        """แสงฟุ้งนอกกรอบ จางออกแบบนุ่ม"""
        out = QPainterPath()
        out.addRect(b.adjusted(-reach * 1.5, -reach * 1.5, reach * 1.5, reach * 1.5))
        out.addRect(b)
        p.save()
        p.setClipPath(out)
        p.setBrush(Qt.NoBrush)
        n = 14
        for i in range(n, 0, -1):
            pen = QPen(_alpha(col, power * (1 - i / (n + 1)) ** 1.6), 2 * reach * i / n)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.drawRect(b)
        p.restore()

    order = {t: n for n, t in enumerate(("check", "p0", "p1", "p2", "p3", "omen", "belt"))}
    for r in sorted((r for r in rows if r["tier"] in order), key=lambda r: order[r["tier"]]):
        h, t, col = r["hit"], r["tier"], QColor(COLOR[r["tier"]])
        g = pitch * .035
        b = QRectF(h.col * pitch + g, h.row * pitch + g, h.w * pitch - 2 * g, h.h * pitch - 2 * g)
        # มีแค่กรอบกับราคา ไม่ย้อมสีทับไอเทม
        if t in PULSE:
            glow(b, col, pitch * .2, 40 + 30 * math.sin(phase * 4))
        elif t not in ("check", "p0"):
            glow(b, col, pitch * .1, 26)
        pen = QPen(col, max(1.5, pitch * {"check": .02, "p0": .035}.get(t, .05)))
        pen.setJoinStyle(Qt.MiterJoin)
        if t == "check":
            pen.setDashPattern([4, 4])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRect(b)
        if t == "omen":                                  # ขาวแดงแบบป้าย divine: กรอบแดง เส้นในขาว
            i = pitch * .042
            p.setPen(QPen(QColor(255, 255, 255), max(1.2, pitch * .026)))
            p.drawRect(b.adjusted(i, i, -i, -i))
        size = pitch * .215
        faint(QRectF(b.left() + pitch * .06, b.bottom() - size * 1.65, b.width() - pitch * .12, size * 1.4),
              r["label"], size, 235)
    for r in rows if state else ():
        h = r["hit"]
        if r["tier"] not in order:                       # บอกเฉพาะชิ้นที่มีกรอบสี ของถูกไม่ขึ้นอะไรเลย
            continue
        txt, back, ink = {"last": ("สุดท้าย!", QColor(225, 18, 30), QColor(255, 255, 255)),
                          "new": ("หาย", QColor(255, 196, 60), QColor(28, 18, 0)),
                          "kept": ("รอได้", QColor(20, 24, 32, 225), QColor(190, 200, 214)),
                          "done": ("ผ่อนแล้ว", QColor(20, 24, 32, 225), QColor(120, 226, 140))}[h.state]
        size = pitch * (.19 if h.state in ("last", "new") else .165)
        f = text_font(size)
        w = QFontMetricsF(f).horizontalAdvance(txt) + size * .6
        b = QRectF((h.col + h.w) * pitch - w - pitch * .05, h.row * pitch + pitch * .05, w, size * 1.45)
        p.setPen(Qt.NoPen)
        p.setBrush(back)
        p.drawRoundedRect(b, size * .2, size * .2)
        p.setFont(f)
        p.setPen(ink)
        p.drawText(b, Qt.AlignCenter, txt)
    for n, line in enumerate(note.split("\n") if note else ()):
        big = n == 0 and "\n" in note
        faint(QRectF(pitch * .4, ROWS * pitch + pitch * (.12 + .42 * n), (COLS - .8) * pitch, pitch * .42), line,
              pitch * (.27 if big else .21), 240 if big else 170)


class Overlay(QWidget):
    """หน้าต่างโปร่งใส คลิกทะลุ ไม่แย่งโฟกัสเกม"""

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.rows, self.pitch, self.msg, self.note = [], 0, "", ""
        self.t0 = 0
        self.anim = QTimer(self, interval=50, timeout=self.update)
        self.off = QTimer(self, singleShot=True, timeout=self.clear)

    def _place(self, x, y, w, h):
        """พิกเซลจอจริง → พิกัด Qt (รองรับ Windows scaling และหลายจอ)"""
        from PySide6.QtGui import QGuiApplication
        best = QGuiApplication.primaryScreen()
        for s in QGuiApplication.screens():
            o, d = s.geometry(), s.devicePixelRatio()
            if QRectF(o.x(), o.y(), o.width() * d, o.height() * d).contains(QPointF(x + w / 2, y + h / 2)):
                best = s
        o, d = best.geometry(), best.devicePixelRatio()
        self.scale = d
        lx, ly = o.x() + (x - o.x()) / d, o.y() + (y - o.y()) / d
        gx, gy = math.floor(lx), math.floor(ly)
        self.shift = ((lx - gx) * d, (ly - gy) * d)
        self.setGeometry(gx, gy, math.ceil(w / d) + 1, math.ceil(h / d) + 1)

    def show_rows(self, rows, gx, gy, pitch, seconds, note="", state=True):
        self.rows, self.pitch, self.msg, self.note, self.state = rows, pitch, "", note, state
        self._place(gx - MX * pitch, gy - MT * pitch, (COLS + 2 * MX) * pitch, (ROWS + MT + MB) * pitch)
        self.t0 = time.time()
        big = any(r["tier"] in PULSE for r in rows)
        self.anim.start() if big else self.anim.stop()
        self.off.start(int(seconds * 1000))
        self.show()
        self.raise_()
        self.update()

    def refresh(self, note):
        """ของบางชิ้นเพิ่งถูกผ่อนหรือซื้อไป วาดใหม่ที่เดิมและต่อเวลาแสดง"""
        self.note = note
        self.off.start()
        self.show()
        self.raise_()
        self.update()

    def show_message(self, txt, cx, y, seconds=1.8):
        self.rows, self.msg = [], txt
        self.anim.stop()
        self._place(cx - 420, y, 840, 80)
        self.off.start(int(seconds * 1000))
        self.show()
        self.raise_()
        self.update()

    def clear(self):
        self.anim.stop()
        self.rows, self.msg = [], ""
        self.hide()

    def paintEvent(self, _):
        p = QPainter(self)
        p.scale(1 / self.scale, 1 / self.scale)
        p.translate(*self.shift)
        if self.msg:
            p.setRenderHint(QPainter.Antialiasing)
            f = QFont("Leelawadee UI")
            f.setPixelSize(28)
            p.setFont(f)
            w = QFontMetricsF(f).horizontalAdvance(self.msg) + 50
            r = QRectF(420 - w / 2, 10, w, 56)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(8, 8, 14, 230))
            p.drawRoundedRect(r, 10, 10)
            p.setPen(QColor(235, 235, 235))
            p.drawText(r, Qt.AlignCenter, self.msg)
        elif self.rows:
            p.translate(MX * self.pitch, MT * self.pitch)
            paint(p, self.rows, self.pitch, time.time() - self.t0, note=self.note, state=self.state)
        p.end()
