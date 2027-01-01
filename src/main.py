"""PoE2 Ritual Overlay: กดหนึ่งครั้ง = อ่านจอหนึ่งครั้ง แล้วไฮไลต์ของแพงในหน้าของสนองบรรณาการ
"กด" คือปุ่มสแกน หรือคลิกปุ่มสุ่มใหม่ในเกม ไม่มีการอ่านจอวนเองตามเวลา"""
import json
import os
import sys
import time
import traceback

HOME = os.path.dirname(os.path.abspath(__file__))        # หาไว้ก่อน ตอนพังแล้วหาไม่ได้


def crash(kind, err, tb):
    """เปิดไม่ขึ้นต้องบอกว่าเพราะอะไร (pythonw ไม่มีจอให้เห็น error)"""
    text = "".join(traceback.format_exception(kind, err, tb))
    here = HOME
    try:
        os.makedirs(os.path.join(here, "data"), exist_ok=True)
        with open(os.path.join(here, "data", "crash.txt"), "w", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        text = "เขียนไฟล์ในโฟลเดอร์นี้ไม่ได้ ย้ายไปไว้ที่อื่น เช่น Desktop\n\n" + text
    if issubclass(kind, ImportError):
        text = "ไลบรารีไม่ครบหรือเสีย ปิดแล้วลบโฟลเดอร์ .venv จากนั้นเปิด START.bat ใหม่\n\n" + text
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text[-1500:] if len(text) > 1500 else text, "PoE2 Ritual Overlay: เปิดไม่ได้", 0x10)
    elif sys.stderr:
        sys.stderr.write(text)


sys.excepthook = crash
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QLocale, QLockFile, QObject, QRectF, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox,
                               QMessageBox, QTabWidget, QVBoxLayout, QWidget)

import updater
from soundpack import Pack, remote as remote_pack
import win
from engine import Grid, Matcher, check_item, find_grid, scan, still_there
from overlay_view import COLOR, GOOD, Overlay, losing, paint, rank, sounds_for, summary, worth
from prices import PriceDB
from sounds import EVENTS, Player, import_file
from stats import Stats

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
DATA.mkdir(exist_ok=True)
CONFIG = HERE / "config.json"
LOG = DATA / "log.txt"
ALBUM = DATA / "album"
BACKUP = DATA / "backup"
FAIL = DATA / "last_fail.jpg"
VERSION = "3.9"
REPO = "nqno-3111/poe2-ritual-overlay"        # ที่ดึงเวอร์ชันใหม่ เปลี่ยนได้ในแท็บทั่วไป


def log(msg):
    try:
        if LOG.exists() and LOG.stat().st_size > 500_000:
            LOG.unlink()
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


def load_config():
    cfg = json.loads((HERE / "config_default.json").read_text("utf-8"))
    try:
        cfg.update(json.loads(CONFIG.read_text("utf-8-sig")))
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"config.json อ่านไม่ได้ ใช้ค่าเริ่มต้น: {e}")
    moved = {"omen": ("omen_jackpot", "omen_high", "omen_mid"), "p2": ("jackpot",), "p1": ("high", "mid")}
    for new, olds in moved.items():                  # เสียงที่เคยตั้งในเวอร์ชันเก่า
        for old in olds:
            f = cfg["sounds"].pop(old, None)
            if f:
                cfg["sounds"].setdefault(new, f)
    for old in ("jackpot_div", "high_div", "mid_div", "omen_div", "dim_cheap", "tier1_div", "tier2_div", "reroll_wait", "deferred_sound",
                "p0_chaos", "show_maybe"):
        cfg.pop(old, None)
    cfg["update_repo"] = cfg["update_repo"] or REPO
    if cfg["hotkey"] not in win.KEYS:
        cfg["hotkey"] = "F7"
    return cfg


# ---------- งานเบื้องหลัง ----------
class Worker(QObject):
    status = Signal(str)
    ready = Signal(object, object, str)
    scanned = Signal(object)
    failed = Signal(str)
    checked = Signal(object, str, int)
    update_found = Signal(object, str, bool)
    update_ready = Signal(object, str)
    pack_found = Signal(str, str, bool)

    def __init__(self):
        super().__init__()
        self.net = ThreadPoolExecutor(1)
        self.cpu = ThreadPoolExecutor(1)
        self.near = {}
        self.dark = False
        self.matcher = self.have = None

    def load(self, league, force=False):
        self.net.submit(self._load, league, force)

    def _load(self, league, force):
        try:
            db = PriceDB(DATA)
            how = db.load(league, force, self.status.emit)
            self.status.emit("กำลังเตรียมไอคอน")
            have = tuple(sorted((i["name"], i["icon"], db.icon_path(i["icon"]).exists()) for i in db.data["items"]))
            if have != self.have:                    # ราคาเปลี่ยนแต่รายการไอเทมเหมือนเดิม ไม่ต้องสร้างใหม่ เครื่องไม่สะดุดตอนเล่น
                refs = db.references()
                if not refs:
                    raise RuntimeError("โหลดไอคอนไม่ได้")
                self.matcher, self.have = Matcher(refs), have
            self.ready.emit(db, self.matcher, how)
        except Exception as e:
            log(traceback.format_exc())
            self.failed.emit(f"โหลดราคาไม่สำเร็จ: {e}")

    def scan(self, rect, matcher, known=None):
        self.cpu.submit(self._scan, rect, matcher, known)

    def _scan(self, rect, matcher, known):
        """known = ตำแหน่งตารางที่เพิ่งเจอ (หลังคลิกสุ่ม) จับภาพเฉพาะตรงนั้น เร็วกว่าทั้งจอ"""
        try:
            t = time.perf_counter()
            size, ox, oy = rect[2:], 0, 0
            if known:
                m = known.pitch * 1.4
                ox, oy = max(0, int(known.x - m)), max(0, int(known.y - m))
                w = min(size[0], int(known.x + 12 * known.pitch + m)) - ox
                h = min(size[1], int(known.y + 10 * known.pitch + m)) - oy
                img = win.grab((rect[0] + ox, rect[1] + oy, w, h))     # อ่านจอหนึ่งครั้งต่อการกดหนึ่งครั้ง
                near = Grid(known.x - ox, known.y - oy, known.pitch)
                g = near if still_there(img, near) else find_grid(img, near=near, screen_h=size[1])
            else:
                img = win.grab(rect)
                g = find_grid(img, near=self.near.get(size))
                if not g:                            # เก็บภาพล่าสุดที่หาไม่เจอไว้ในเครื่อง ใช้แนบรายงานปัญหา
                    cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tofile(str(FAIL))
            self.dark = float(img[::16, ::16].mean()) < 1.5      # จับได้แต่จอดำ = เกมเป็น Fullscreen แท้
            took = time.perf_counter() - t
            hits = scan(img, g, matcher) if g else []
            shot = self._crop(img, g) if g else None
            if g:
                g = Grid(g.x + ox, g.y + oy, g.pitch, g.score)
                self.near[size] = g
            log(f"scan {'click' if known else 'key'} {size} pitch={g.pitch if g else 0:.1f} hits={len(hits)} "
                f"unknown={sum(x.unknown for x in hits)} grab={took:.2f}s total={time.perf_counter() - t:.2f}s")
            self.scanned.emit((rect, g, hits, shot))
        except Exception as e:
            log(traceback.format_exc())
            self.failed.emit(f"อ่านจอไม่สำเร็จ: {e}")
            self.scanned.emit((rect, None, [], None))

    @staticmethod
    def _crop(img, g):
        """เฉพาะบริเวณตาราง เผื่อเก็บเข้าอัลบั้ม คืน (ภาพ, ตำแหน่งตารางในภาพ)"""
        p = g.pitch
        x, y = max(0, int(g.x - .6 * p)), max(0, int(g.y - .6 * p))
        return img[y:int(g.y + 11.4 * p), x:int(g.x + 12.6 * p)].copy(), (g.x - x, g.y - y, p)

    # ---------- อัปเดตโปรแกรม ----------
    def find_update(self, repo, folders, asked, take=False):
        """take = เอาชุดเสียงใหม่มาใช้เลย  ไม่งั้นแค่บอกว่ามี"""
        self.net.submit(self._find_sounds, repo, asked, asked or take)
        self.net.submit(self._find_update, repo, folders, asked)

    def _find_sounds(self, repo, asked, take):
        how, err = "", ""
        try:
            d, pack = remote_pack(repo) if repo else None, Pack(DATA / "pack")
            if pack.behind(d):
                if take:
                    pack.install(repo, d)
                how = "done" if take else "new"
        except Exception as e:
            log(f"อัปเดตชุดเสียงไม่ได้: {e}")
            err = f"อัปเดตเสียงไม่ได้: {e}"
        self.pack_found.emit(how, err, asked)

    def _find_update(self, repo, folders, asked):
        """asked = ผู้ใช้กดปุ่มเอง  ถ้าไม่ใช่ ดูแค่ GitHub และไม่บอกข้อผิดพลาด"""
        got, err = None, ""
        if repo:
            try:
                got = updater.online(repo, VERSION)
            except Exception as e:
                log(f"เช็คอัปเดตจาก GitHub ไม่ได้: {e}")
                err = f"เช็ค GitHub ไม่ได้: {e}"
        if asked and not got:
            got = updater.newest_zip(folders, VERSION)
        self.update_found.emit(got, err, asked)

    def prepare(self, files, version):
        self.net.submit(self._prepare, files, version)

    def _prepare(self, files, version):
        try:
            updater.trial(files, HERE)
            self.update_ready.emit(files, "")
        except Exception as e:
            log(traceback.format_exc())
            self.update_ready.emit(None, str(e))

    def check(self, rect, g, row, turn):
        self.cpu.submit(self._check, rect, g, row, turn)

    def _check(self, rect, g, row, turn):
        try:
            self.checked.emit(row, check_item(win.grab(rect), g, row["hit"]), turn)
        except Exception:
            log(traceback.format_exc())


class Bars(QWidget):
    """กราฟแท่งมูลค่า 40 รอบล่าสุด (สเกลราก เพราะ big drop สูงกว่าปกติเป็นร้อยเท่า)"""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(90)
        self.rolls, self.fmt, self.tiers = [], str, (1, 5, 10)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(16, 15, 21))
        rolls = self.rolls[-40:]
        if not rolls:
            return
        top = max(r["v"] for r in rolls) or 1
        w = self.width() / 40
        for i, r in enumerate(rolls):
            v = max((i[1] for i in r["items"]), default=0)
            t = next((k for k, at in zip(("p3", "p2", "p1"), self.tiers[::-1]) if v >= at), "low")
            h = max(2, (r["v"] / top) ** .5 * (self.height() - 24))
            p.fillRect(QRectF(i * w + 1, self.height() - h, w - 2, h), COLOR[t])
        p.setPen(QColor(190, 188, 182))
        p.drawText(6, 15, f"มูลค่าต่อรอบ {len(rolls)} รอบล่าสุด  สูงสุด {self.fmt(top)}")


# ---------- หน้าต่างตั้งค่า ----------
class Main(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"PoE2 Ritual Overlay {VERSION}")
        self.setMinimumWidth(430)
        self.cfg = load_config()
        self.db = self.matcher = None
        self.busy = self.relaunch = self.quiet = False
        self.booting = True
        self.since = 0                               # เริ่มอ่านจอเมื่อไร ใช้กันค้าง
        self.was_down = self.was_click = True
        self.armed = False                           # เปิดหน้า Ritual อยู่ (รู้จากการสแกนที่เจอครั้งล่าสุด)
        self.turn = 0                                # เลขรอบการสุ่ม ใช้ทิ้งผลที่มาช้ากว่าการสุ่มครั้งใหม่
        self.sig = None
        self.last_told = set()
        self.grid = None
        self.overlay = Overlay()
        self.hidden_ok = win.WINDOWS and win.hide_from_capture(self.overlay.winId())
        self.player = Player(DATA, log, self)
        self.pack = Pack(DATA / "pack")
        self.snd_note = self.new_ver = ""
        self.new_snd = False
        self.load_sounds()
        self.rows, self.view, self.tapped = [], None, None
        self.stats = Stats(DATA, log)
        self.fails = self.smooth = 0                 # อ่านพลาดติดกัน / อ่านได้ดีติดกันกี่ครั้ง
        self.stale = 0                               # ของยังเหมือนเดิมติดกันกี่ครั้ง
        self.retry = False                           # รอบล่าสุดอ่านไม่ทัน คลิกถัดไปให้อ่านใหม่
        self.clicked_at = 0
        self.counted = 0                             # เลขรอบล่าสุดที่จดสถิติแล้ว

        self.state = QLabel("กำลังเริ่ม")
        self.state.setWordWrap(True)
        self.last = QLabel("ยังไม่ได้สแกน")
        self.last.setWordWrap(True)
        self.key = QComboBox()
        self.key.addItems(list(win.KEYS))
        self.key.setCurrentText(self.cfg["hotkey"])

        def spin(k, hi=9999):
            s = QDoubleSpinBox(decimals=2, minimum=0, maximum=hi, singleStep=.1, suffix=" div")
            s.setValue(self.cfg[k])
            s.valueChanged.connect(self.save)
            return s
        self.t0 = QDoubleSpinBox(decimals=1, minimum=0, maximum=9999, singleStep=1, suffix=" chaos")
        self.t0.setValue(self.cfg["min_chaos"])
        self.t0.valueChanged.connect(self.save)
        self.t1, self.t2, self.t3 = spin("p1_div"), spin("p2_div"), spin("p3_div")
        self.auto = QCheckBox("สแกนให้หลังคลิกสุ่มใหม่ (คลิกหนึ่งครั้ง อ่านจอหนึ่งครั้ง)", checked=self.cfg["auto_reroll"])
        self.wait = QDoubleSpinBox(decimals=2, minimum=.2, maximum=3, singleStep=.05, suffix=" วินาที")
        self.wait.setValue(self.cfg["wait"])
        self.st = QCheckBox("บอกว่าชิ้นไหนจะหาย ชิ้นไหนรอได้ และควรผ่อนอะไรก่อน", checked=self.cfg["show_state"])
        self.sec = QSpinBox(minimum=2, maximum=120, suffix=" วินาที", value=int(self.cfg["show_seconds"]))
        self.vol = QSpinBox(minimum=0, maximum=100, suffix=" %", value=int(self.cfg["volume"]))
        self.always = QLineEdit(", ".join(self.cfg["always_show"]))
        self.ignore = QLineEdit(", ".join(self.cfg["ignore"]))
        self.maybe = QCheckBox("ขึ้นเส้นประที่ของรูปซ้ำซึ่งอาจแพง เช่น Chaos Orb กับ Perfect Chaos Orb", checked=self.cfg["show_same_art"])
        self.snd = QCheckBox("เปิดเสียง", checked=self.cfg["sound"])
        self.psnd = QCheckBox("ใช้ชุดเสียงของโปรแกรม (กดอัปเดตเพื่อรับเสียงล่าสุด)", checked=self.cfg["pack_sounds"])
        self.psnd.toggled.connect(lambda on: (self.cfg.update(pack_sounds=on), self.sounds_changed()))

        self.rec = QCheckBox("จดสถิติทุกรอบ", checked=self.cfg["stats"])
        self.alb = QCheckBox("เก็บภาพเมื่อเจอเข็มขัดแพง หรือของตั้งแต่ขั้น 2", checked=self.cfg["album"])
        self.lim = QSpinBox(minimum=0, maximum=500, suffix=" ครั้ง", specialValueText="ไม่เตือน",
                            value=int(self.cfg["roll_limit"]))

        def page(*rows):
            w = QWidget()
            f = QFormLayout(w)
            for r in rows:
                f.addRow(*r) if isinstance(r, tuple) else f.addRow(r)
            return w
        self.b_ref = QPushButton("อัปเดตราคาจาก poe.ninja")
        self.b_img = QPushButton("ลองกับไฟล์ภาพ")
        row = QHBoxLayout()
        row.addWidget(self.b_ref)
        row.addWidget(self.b_img)
        self.b_up = QPushButton("อัปเดตโปรแกรม / เสียง")
        self.b_up.clicked.connect(lambda: self.look_update())
        row.addWidget(self.b_up)
        self.repo = QLineEdit(self.cfg["update_repo"], placeholderText=REPO)
        self.repo.editingFinished.connect(self.save)
        self.aup = QCheckBox("ติดตั้งเวอร์ชันใหม่ให้เองตอนเปิดโปรแกรม", checked=self.cfg["auto_update"])
        self.aup.toggled.connect(self.save)
        self.b_rep = QPushButton("สร้างไฟล์แจ้งปัญหา")
        self.b_rep.clicked.connect(lambda: self.report())
        self.b_old = QPushButton("ย้อนกลับเวอร์ชันก่อน")
        self.b_old.clicked.connect(lambda: self.rollback())
        self.b_old.setEnabled((BACKUP / f"{updater.NAME}.zip").exists())
        tabs = QTabWidget()
        tabs.addTab(page(("ปุ่มสแกน", self.key), self.auto, ("รอหลังคลิกสุ่ม", self.wait),
                         ("แสดงค้างไว้", self.sec), ("เตือนเมื่อสุ่มครบ", self.lim),
                         self.st, self.maybe, self.alb, self.rec,
                         ("GitHub สำหรับอัปเดต", self.repo), self.aup, self.b_old, self.b_rep), "ทั่วไป")
        tabs.addTab(page(("เริ่มแสดง (เขียว ไม่มีเสียง) ตั้งแต่", self.t0), ("ฟ้า ตั้งแต่", self.t1),
                         ("ม่วง ตั้งแต่", self.t2), ("ส้ม ตั้งแต่", self.t3),
                         QLabel("เข็มขัด (ชมพู) และ Omen (ขาวแดง) เริ่มที่ราคาขั้นฟ้า"),
                         ("เตือนเสมอ (ชื่ออังกฤษ คั่นด้วย ,)", self.always), ("ไม่ต้องเตือน", self.ignore)), "เกณฑ์ราคา")
        tabs.addTab(self.sound_page(), "เสียง")
        tabs.addTab(self.stats_page(), "สถิติ")
        lay = QVBoxLayout(self)
        lay.addWidget(self.state)
        lay.addWidget(tabs)
        lay.addWidget(self.last)
        lay.addLayout(row)

        self.key.currentTextChanged.connect(self.save)
        for w in (self.always, self.ignore):
            w.editingFinished.connect(self.save)
        for w in (self.sec, self.vol, self.lim):
            w.valueChanged.connect(self.save)
        for w in (self.st, self.maybe, self.snd, self.rec, self.alb):
            w.toggled.connect(self.save)
        self.b_ref.clicked.connect(lambda: self.reload(True))
        self.b_img.clicked.connect(self.try_file)
        self.wait.valueChanged.connect(self.save)
        self.auto.toggled.connect(self.save)

        self.work = Worker()
        self.work.status.connect(self.state.setText)
        self.work.failed.connect(self.on_fail)
        self.work.ready.connect(self.on_ready)
        self.work.scanned.connect(self.on_scan)
        self.work.checked.connect(self.on_check)
        self.work.update_found.connect(self.on_update)
        self.work.pack_found.connect(self.on_pack)
        self.work.update_ready.connect(self.on_prepared)
        self.tap = QTimer(self, singleShot=True, interval=450, timeout=self.look)
        self.after = QTimer(self, singleShot=True, timeout=lambda: self.fire(True))
        self.again = QTimer(self, singleShot=True, timeout=self.reload)
        self.reload()
        self.warned = False
        if win.WINDOWS:
            self.guard = QTimer(self, interval=5000, timeout=self.look_admin)
            self.guard.start()
        self.peek()
        self.fresh = QTimer(self, interval=15 * 60 * 1000, timeout=self.reload)
        self.fresh.start()
        self.hourly = QTimer(self, interval=61 * 60 * 1000, timeout=self.peek)
        self.hourly.start()
        if win.WINDOWS:
            self.poll = QTimer(self, interval=15, timeout=self.tick)
            self.poll.setTimerType(Qt.PreciseTimer)
            self.poll.start()

    # ---------- เสียง ----------
    def sound_page(self):
        inner = QWidget()
        self.sgrid = QGridLayout(inner)
        self.sgrid.setColumnStretch(1, 1)
        box = QScrollArea(widgetResizable=True)
        box.setWidget(inner)
        box.setMinimumHeight(330)
        w = QWidget()
        lay = QVBoxLayout(w)
        top = QFormLayout()
        top.addRow(self.snd)
        top.addRow(self.psnd)
        top.addRow("ความดัง", self.vol)
        lay.addLayout(top)
        lay.addWidget(box)
        self.fill_sounds()
        return w

    def load_sounds(self, volume=None):
        pack = self.pack.events() if self.cfg["pack_sounds"] else {}
        self.player.setup(self.cfg["volume"] if volume is None else volume, self.cfg["sounds"], pack)

    def pick_pack(self, r):
        """ไฟล์ที่ผู้ใช้ตั้งเองตามสีมาก่อนเสียงเฉพาะชิ้นของชุดเสียง"""
        if not self.cfg["pack_sounds"] or self.cfg["sounds"].get(r["tier"]):
            return None
        return self.pack.pick(r, self.db.data["chaos"])

    def fill_sounds(self):
        g = self.sgrid
        while g.count():
            x = g.takeAt(0).widget()
            if x:
                x.hide()
                x.deleteLater()

        def button(txt, fn, r, c):
            b = QPushButton(txt)
            b.clicked.connect(lambda *_: fn())
            g.addWidget(b, r, c)
            return b

        def shown(f, pack=None):
            lab = QLabel(Path(f).name if f else f"ชุดเสียง: {pack['name']}" if pack else "เสียงในตัว")
            lab.setToolTip(str(f or ""))
            return lab
        r = 0
        for key, text in EVENTS.items():
            own = self.cfg["sounds"].get(key)
            g.addWidget(QLabel(text), r, 0)
            g.addWidget(shown(own, self.pack.d["events"].get(key) if self.cfg["pack_sounds"] else None), r, 1)
            button("ฟัง", lambda k=key: self.player.play(k), r, 2)
            button("เลือกไฟล์", lambda k=key: self.pick_event(k), r, 3)
            button("ใช้เสียงเดิม", lambda k=key: self.reset_event(k), r, 4).setEnabled(bool(own))
            r += 1
        extra = [(f"{s['div']:g} div ขึ้นไป" if "div" in s else f"{s['chaos']:g}c ขึ้นไป", s) for s in self.pack.d["prices"]]
        extra += list(self.pack.d["items"].items())
        if extra and self.cfg["pack_sounds"]:
            g.addWidget(QLabel(f"<b>จากชุดเสียงของโปรแกรม (ชุดที่ {self.pack.d['v']})</b>"), r, 0, 1, 5)
            r += 1
            for text, s in extra:
                g.addWidget(QLabel(text), r, 0)
                g.addWidget(shown(None, s), r, 1)
                button("ฟัง", lambda s=s: self.player.play([str(self.pack.folder / s["file"])]), r, 2)
                r += 1
        g.addWidget(QLabel("<b>เสียงเฉพาะไอเทม</b>"), r, 0, 1, 5)
        r += 1
        for name, f in self.cfg["item_sounds"]:
            g.addWidget(QLabel(name), r, 0)
            g.addWidget(shown(f), r, 1)
            button("ฟัง", lambda f=f: self.player.play([f]), r, 2)
            button("เลือกไฟล์", lambda n=name: self.pick_item(n), r, 3)
            button("ลบ", lambda n=name: self.drop_item(n), r, 4)
            r += 1
        self.new_item = QLineEdit(placeholderText="ชื่ออังกฤษ เช่น Omen of Light")
        if self.db:
            from PySide6.QtWidgets import QCompleter
            c = QCompleter(sorted(self.db.by_name), self.new_item)
            c.setCaseSensitivity(Qt.CaseInsensitive)
            c.setFilterMode(Qt.MatchContains)
            self.new_item.setCompleter(c)
        g.addWidget(self.new_item, r, 0, 1, 3)
        button("เพิ่มเสียง", lambda: self.pick_item(self.new_item.text().strip()), r, 3)

    def ask_sound(self):
        f, _ = QFileDialog.getOpenFileName(self, "เลือกไฟล์เสียง", "", "เสียง (*.wav *.mp3)")
        if not f:
            return None
        try:
            return str(import_file(f, DATA / "sounds"))
        except OSError as e:
            self.last.setText(f"คัดลอกไฟล์เสียงไม่ได้: {e}")
            return None

    def sounds_changed(self):
        self.load_sounds()
        self.save()
        self.fill_sounds()

    def pick_event(self, key):
        f = self.ask_sound()
        if f:
            self.cfg["sounds"][key] = f
            self.sounds_changed()
            self.player.play(key)

    def reset_event(self, key):
        self.cfg["sounds"].pop(key, None)
        self.sounds_changed()

    def pick_item(self, name):
        if not name:
            self.last.setText("ใส่ชื่อไอเทมก่อน")
            return
        real = next((n for n in self.db.by_name if n.lower() == name.lower()), None) if self.db else name
        if not real:
            self.last.setText(f"ไม่เจอไอเทมชื่อ “{name}” เลือกจากรายชื่อที่ขึ้นตอนพิมพ์")
            return
        f = self.ask_sound()
        if f:
            self.cfg["item_sounds"] = [x for x in self.cfg["item_sounds"] if x[0] != real] + [[real, f]]
            self.sounds_changed()
            self.player.play([f])

    def drop_item(self, name):
        self.cfg["item_sounds"] = [x for x in self.cfg["item_sounds"] if x[0] != name]
        self.sounds_changed()

    # ---------- อัปเดตโปรแกรม ----------
    def peek(self):
        """ตอนเปิดและทุกชั่วโมง: บอกบนปุ่มว่ามีของใหม่ ไม่ติดตั้งเองจนกว่าจะกด"""
        self.work.find_update(self.cfg["update_repo"], [], False, self.booting and self.cfg["auto_update"])

    def look_update(self):
        where = [QStandardPaths.writableLocation(x) for x in (QStandardPaths.DownloadLocation, QStandardPaths.DesktopLocation)]
        self.b_up.setEnabled(False)
        self.last.setText("กำลังหาเวอร์ชันและเสียงใหม่")
        self.work.find_update(updater.clean_repo(self.repo.text()) or REPO, [w for w in where if w], True)

    def name_button(self):
        self.b_up.setText(f"อัปเดตเป็น {self.new_ver}" if self.new_ver else
                          "มีเสียงใหม่ กดอัปเดต" if self.new_snd else "อัปเดตโปรแกรม / เสียง")

    def on_pack(self, how, err, asked):
        """ผลของชุดเสียง มาก่อนผลของตัวโปรแกรมเสมอ  เสียงใหม่ใช้ได้ทันที ไม่ต้องเปิดโปรแกรมใหม่"""
        self.snd_note = err
        if how == "done":
            self.pack = Pack(DATA / "pack")
            self.load_sounds()
            self.fill_sounds()
            self.snd_note = f"ได้เสียงใหม่แล้ว (ชุดที่ {self.pack.d['v']})"
            if not asked:
                self.last.setText(self.snd_note)
        if not err:
            self.new_snd = how == "new"
        self.name_button()

    def on_update(self, got, err, asked):
        self.b_up.setEnabled(True)
        if got:
            self.new_ver = got[0]
            self.name_button()
        if not asked:
            first, self.booting = self.booting, False
            if got:
                if first and self.cfg["auto_update"]:        # เฉพาะตอนเพิ่งเปิด ไม่ปิดโปรแกรมใส่ระหว่างเล่น
                    try:
                        self.quiet = True
                        self.b_up.setEnabled(False)
                        self.last.setText(f"กำลังอัปเดตเป็น {got[0]} แล้วจะเปิดใหม่ให้เอง")
                        self.work.prepare(updater.read_zip(got[1])[1], got[0])
                    except updater.UpdateError as e:
                        self.on_prepared(None, str(e))
            return
        if got:
            self.offer(got[1], got[2])
            return
        self.last.setText(" • ".join(x for x in (self.snd_note or "เสียงเป็นชุดล่าสุดแล้ว",
                                                 err or f"โปรแกรม {VERSION} เป็นตัวล่าสุดแล้ว") if x))
        if not err:
            return
        if QMessageBox.question(self, "อัปเดตโปรแกรม", (err + "\n" if err else "") + "ไม่เจอเวอร์ชันใหม่ใน Downloads"
                                "\nเลือกไฟล์ zip เองไหม") == QMessageBox.Yes:
            f, _ = QFileDialog.getOpenFileName(self, "เลือกไฟล์อัปเดต", "", "zip (*.zip)")
            if f:
                self.offer(Path(f).read_bytes(), Path(f).name)

    def offer(self, blob, source, title="อัปเดตโปรแกรม"):
        try:
            v, files = updater.read_zip(blob)
        except updater.UpdateError as e:
            QMessageBox.warning(self, title, str(e))
            return
        text = f"เปลี่ยนจาก {VERSION} เป็น {v}\nที่มา: {source}\n\n{updater.news(files, VERSION)}".rstrip()
        if QMessageBox.question(self, title, text + "\n\nติดตั้งแล้วเปิดใหม่เลยไหม") == QMessageBox.Yes:
            self.b_up.setEnabled(False)
            self.last.setText(f"กำลังตรวจเวอร์ชัน {v}")
            self.work.prepare(files, v)

    def on_prepared(self, files, err):
        self.b_up.setEnabled(True)
        if not err:
            try:
                updater.install(files, HERE, BACKUP)
            except (OSError, updater.UpdateError) as e:
                err = str(e)
        if err:
            self.last.setText("ไม่ได้อัปเดต ของเดิมยังใช้ได้ปกติ")
            log(f"อัปเดตไม่สำเร็จ: {err}")
            if not self.quiet:
                QMessageBox.warning(self, "อัปเดตโปรแกรม", f"ไม่ได้อัปเดต ของเดิมยังใช้ได้ปกติ\n{err}")
            self.quiet = False
            return
        self.relaunch = True
        self.close()

    def rollback(self):
        f = BACKUP / f"{updater.NAME}.zip"
        if f.exists():
            self.offer(f.read_bytes(), "ไฟล์สำรองในเครื่อง", "ย้อนกลับเวอร์ชันก่อน")

    # ---------- สถิติ ----------
    def stats_page(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.scope = QComboBox()
        for text, key in (("ตั้งแต่เปิดโปรแกรม", "session"), ("วันนี้", "day"), ("ทั้งหมด", "all")):
            self.scope.addItem(text, key)
        self.bars = Bars()
        self.s_text = QLabel()
        self.s_text.setWordWrap(True)
        self.s_text.setTextFormat(Qt.RichText)
        self.s_text.setAlignment(Qt.AlignTop)
        row = QHBoxLayout()
        for text, fn in (("เปิดอัลบั้ม", self.open_album), ("ส่งออก CSV", self.export), ("เริ่มจดใหม่", self.new_stats)):
            b = QPushButton(text)
            b.clicked.connect(lambda *_, f=fn: f())
            row.addWidget(b)
        for x in (self.scope, self.bars, self.s_text):
            lay.addWidget(x)
        lay.addStretch(1)
        lay.addLayout(row)
        self.scope.currentIndexChanged.connect(lambda *_: self.show_stats())
        return w

    def show_stats(self):
        if not self.db:
            return
        fmt, rolls = self.db.fmt, self.stats.pick(self.scope.currentData())
        self.bars.rolls, self.bars.fmt = rolls, fmt
        self.bars.tiers = self.cfg["p1_div"], self.cfg["p2_div"], self.cfg["p3_div"]
        self.bars.update()
        if not rolls:
            self.s_text.setText("ยังไม่มีข้อมูล สแกนหน้า Ritual แล้วโปรแกรมจะจดให้เอง")
            return
        r = self.stats.report(rolls, self.cfg["p1_div"], self.cfg["p2_div"])
        pct, word = self.stats.luck()
        luck = (f"<b>{word}</b> ดีกว่าค่าปกติของตัวเอง {pct:.0f}% (วัดจาก 20 รอบล่าสุด)" if pct is not None
                else f"ต้องจดอีก {word} รอบถึงจะวัดได้")
        best = "<br>".join(f"&nbsp;&nbsp;{n} &nbsp;{fmt(v)}" for n, v, _ in r["best"]) or "&nbsp;&nbsp;ยังไม่เจอ"
        often = ", ".join(f"{n} ×{k}" for n, k in r["often"]) or "ยังไม่เจอ"
        self.s_text.setText(
            f"ดู {r['n']} รอบ (เปิดหน้า {r['open']}, สุ่มใหม่ {r['n'] - r['open']})<br>"
            f"มูลค่าของที่เสนอ เฉลี่ย <b>{fmt(r['avg'])}</b> ต่อรอบ (ไม่ใช่กำไร ยังไม่หักบรรณาการ)<br>"
            f"เจอของ {self.cfg['p1_div']:g} div+ {r['hit']} รอบ • {self.cfg['p2_div']:g} div+ {r['jackpot']} รอบ"
            f" • ไม่เจอ {self.cfg['p2_div']:g} div+ มา {r['dry']} รอบ<br>"
            f"มาตรวัดความเกลือ: {luck}<br><br><b>แพงสุด</b><br>{best}<br><br><b>เจอบ่อย</b><br>&nbsp;&nbsp;{often}")

    def record(self, rows, shot):
        """จดหนึ่งรอบ คืน True ถ้าเป็นรอบใหม่"""
        reroll, self.counted = self.turn - self.counted, self.turn
        new = self.stats.add(rows, reroll, self.db.data["league"], self.cfg["stats"])
        if new:
            self.show_stats()
        best = next((r for r in worth(rows) if not r["hit"].deferred and (r["tier"] in ("belt", "p2", "p3")
                                                                     or r["v"] >= self.cfg["p2_div"])), None)
        if new and best and shot and self.cfg["album"]:
            try:
                ALBUM.mkdir(exist_ok=True)
                img, (gx, gy, p) = shot
                name = "".join(c for c in best["name"].split(" (")[0] if c.isalnum() or c == " ")
                self.draw(img, gx, gy, p, rows).save(str(ALBUM / f"{datetime.now():%Y-%m-%d %H%M%S} {name}.jpg"), "JPG", 90)
            except Exception:
                log(traceback.format_exc())
        return new

    def open_album(self):
        ALBUM.mkdir(exist_ok=True)
        if win.WINDOWS:
            os.startfile(ALBUM)

    def export(self):
        f, _ = QFileDialog.getSaveFileName(self, "ส่งออกสถิติ", "ritual-stats.csv", "CSV (*.csv)")
        if f:
            try:
                self.stats.export(f)
                self.last.setText(f"ส่งออกแล้ว: {Path(f).name}")
            except OSError as e:
                self.last.setText(f"ส่งออกไม่ได้ ปิดไฟล์ใน Excel ก่อนแล้วลองใหม่ ({e})")

    def new_stats(self):
        ask = "เริ่มจดสถิติใหม่จากศูนย์? ของเดิมจะถูกเก็บเป็นไฟล์สำรองในโฟลเดอร์ data"
        if QMessageBox.question(self, "เริ่มจดใหม่", ask) == QMessageBox.Yes:
            if self.stats.file.exists():
                self.stats.file.rename(DATA / f"history-{datetime.now():%Y%m%d-%H%M%S}.jsonl")
            self.stats = Stats(DATA, log)
            self.show_stats()

    # ---------- ตั้งค่า ----------
    def save(self, *_):
        names = lambda w: [n.strip() for n in w.text().split(",") if n.strip()]
        vol = self.vol.value()
        if vol != self.cfg["volume"]:
            self.load_sounds(vol)
        self.cfg.update(hotkey=self.key.currentText(), min_chaos=self.t0.value(), p1_div=self.t1.value(), p2_div=self.t2.value(), p3_div=self.t3.value(),
                        show_same_art=self.maybe.isChecked(), show_state=self.st.isChecked(), auto_update=self.aup.isChecked(),
                        auto_reroll=self.auto.isChecked(), wait=round(self.wait.value(), 2),
                        always_show=names(self.always), ignore=names(self.ignore),
                        show_seconds=self.sec.value(), volume=vol,
                        sound=self.snd.isChecked(), stats=self.rec.isChecked(), album=self.alb.isChecked(),
                        roll_limit=self.lim.value(), update_repo=updater.clean_repo(self.repo.text()) or REPO)
        tmp = CONFIG.with_suffix(".tmp")             # เขียนไฟล์สำรองก่อนสลับ ค่าจะไม่หายถ้าเครื่องดับกลางคัน
        try:
            tmp.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=2), "utf-8")
            os.replace(tmp, CONFIG)
        except OSError as e:                         # แอนตี้ไวรัสหรือ OneDrive จับไฟล์อยู่ ครั้งหน้าค่อยเขียน
            log(f"บันทึกค่าไม่ได้: {e}")
        self.was_down = True                         # กันปุ่มที่เพิ่งเลือกทำงานทันที
        if self.db:
            self.show_ready()

    def reload(self, force=False):
        self.b_ref.setEnabled(False)
        self.work.load(self.cfg["league"], force)

    def on_ready(self, db, matcher, how):
        first = self.db is None
        self.db, self.matcher = db, matcher
        self.show_stats()
        if first:
            self.fill_sounds()                       # มีรายชื่อไอเทมให้ค้นแล้ว
        self.b_ref.setEnabled(True)
        self.show_ready(" (ราคาเก่า ต่อเน็ตไม่ได้)" if how == "old" else "")
        if how == "old" or db.missing or db.data.get("failed"):
            self.again.start(90_000)                 # ยังไม่ครบ ลองเก็บส่วนที่ขาดอีกที

    def show_ready(self, extra=""):
        d = self.db.data
        when = datetime.fromtimestamp(d["ts"]).strftime("%d/%m %H:%M")
        miss = f"\nหมวดที่ดึงไม่ได้: {', '.join(d['failed'])} (กำลังลองใหม่)" if d.get("failed") else ""
        if self.db.missing:
            miss += f"\nไอคอนยังไม่ครบ ขาด {self.db.missing} ตัว ไอเทมพวกนั้นจะยังมองไม่เห็น (กำลังลองใหม่)"
        then = " ครั้งแรกครั้งเดียว แล้วคลิกสุ่มได้เลย" if self.cfg["auto_reroll"] else ""
        self.state.setText(f"พร้อมแล้ว เปิดหน้า Ritual แล้วกด {self.cfg['hotkey']}{then}\n"
                           f"ลีก {d['league']} • {len(d['items'])} รายการ • ราคาเมื่อ {when}{extra}{miss}")

    def on_fail(self, msg):
        self.b_ref.setEnabled(True)
        if self.db is None and msg.startswith("โหลดราคา"):
            msg += "\nจะลองใหม่เองใน 20 วินาที"
            self.again.start(20_000)
        self.state.setText(msg)

    def look_admin(self):
        if win.game_is_admin(self.cfg["window_title"]):
            self.state.setText("เกมเปิดแบบ Run as administrator โปรแกรมจึงมองไม่เห็นปุ่มที่กดในเกม\n"
                               "ปิดโปรแกรมนี้ แล้วคลิกขวา START.bat เลือก Run as administrator")
            self.warned = True
        elif self.warned and self.db:
            self.warned = False
            self.show_ready()

    def report(self):
        """รวมไฟล์สำหรับส่งให้ดูปัญหา อยู่ในเครื่องจนกว่าผู้ใช้จะส่งเอง"""
        import platform
        import zipfile
        d = self.db.data if self.db else {}
        rect, front = win.game_rect(self.cfg["window_title"]) if win.WINDOWS else (None, False)
        info = [f"version {VERSION}", f"python {sys.version}", platform.platform(), f"game {rect} front={front}",
                f"admin_problem {win.WINDOWS and win.game_is_admin(self.cfg['window_title'])}", f"capture_hide {self.hidden_ok}",
                *(f"screen {s.name()} {s.geometry()} x{s.devicePixelRatio()}" for s in QApplication.screens()),
                f"league {d.get('league')} items {len(d.get('items', []))} failed {d.get('failed')}",
                f"icons missing {self.db.missing if self.db else '-'}", f"busy {self.busy} armed {self.armed}", str(self.cfg)]
        out = DATA / "report.zip"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("info.txt", "\n".join(info))
            for f in (LOG, DATA / "crash.txt", DATA / "fault.txt", FAIL):
                if f.exists():
                    z.write(f, f.name)
        self.last.setText("สร้าง report.zip แล้ว ข้างในมีภาพหน้าจอเกมครั้งล่าสุดที่หาตารางไม่เจอ ดูก่อนส่งให้คนอื่น")
        if win.WINDOWS:
            os.startfile(DATA)

    # ---------- วงรอบหลัก ----------
    def tick(self):
        down = win.key_down(win.KEYS[self.cfg["hotkey"]])
        pressed, self.was_down = down and not self.was_down, down
        click = win.key_down(win.left_button())
        clicked, self.was_click = click and not self.was_click, click
        esc = win.key_down(0x1B)                     # ต้องถามทุกรอบ ไม่งั้นได้การกดเก่าค้างมา
        if self.armed or self.overlay.isVisible():
            front = win.in_front(self.cfg["window_title"])
            if esc:                                  # Esc ปิดหน้า Ritual แล้ว เลิกรอการคลิกสุ่ม
                self.disarm()
                self.overlay.clear()
            elif not front:
                self.after.stop()
                self.overlay.clear()
            elif clicked and self.grid and self.on_reroll():
                self.turn += 1
                self.tap.stop()
                self.overlay.clear()                 # สุ่มใหม่แล้ว ผลเก่าใช้ไม่ได้
                if self.cfg["auto_reroll"] and self.armed:
                    self.clicked_at, self.retry = time.perf_counter(), False
                    self.after.start(int(self.cfg["wait"] * 1000))   # คลิกรัว = นับใหม่ อ่านแค่ครั้งสุดท้าย
            elif clicked and self.retry and self.armed and self.cfg["auto_reroll"]:
                self.retry = False                   # คลิกอื่นหลังอ่านไม่ทัน: อ่านใหม่หนึ่งครั้ง
                self.after.start(120)
            elif clicked and self.rows and self.overlay.isVisible() and self.cfg["auto_reroll"]:
                self.tapped = self.row_at_cursor()
                if self.tapped and (self.tapped["tier"] in (*GOOD, "check")):
                    self.tap.start()
        if self.busy and time.monotonic() - self.since > 8:
            log("อ่านจอค้าง เริ่มตัวอ่านใหม่")
            self.work.cpu = ThreadPoolExecutor(1)
            self.busy = False
            self.turn += 1
        if pressed:
            self.after.stop()
            self.fire()

    def on_reroll(self):
        x, y = win.cursor()
        gx, gy, p = self.grid
        return .97 < (x - gx) / p < 2.08 and -1.44 < (y - gy) / p < -.31

    def row_at_cursor(self):
        x, y = win.cursor()
        gx, gy, p = self.grid
        c, r = (x - gx) / p, (y - gy) / p
        return next((w for w in self.rows if w["hit"].col <= c < w["hit"].col + w["hit"].w
                     and w["hit"].row <= r < w["hit"].row + w["hit"].h), None)

    def look(self):
        """หลังคลิกของในตาราง: อ่านจอหนึ่งครั้ง ดูเฉพาะช่องที่คลิกว่าผ่อนแล้วหรือถูกซื้อไป
        ไม่แปลทั้งตารางใหม่ เพราะตอนนั้นกล่องข้อความของไอเทมบังช่องข้างๆ อยู่"""
        rect, front = win.game_rect(self.cfg["window_title"])
        if self.tapped and self.view and front and rect == self.view[0] and not self.busy:
            if not self.hidden_ok:
                self.overlay.hide()
            QTimer.singleShot(0 if self.hidden_ok else 80,
                              lambda t=self.tapped, n=self.turn: self.work.check(*self.view, t, n))

    def on_check(self, row, state, turn):
        if turn != self.turn or not any(r is row for r in self.rows):
            return
        if state == "gone":
            self.rows.remove(row)
        else:
            row["hit"].state = state
        self.sig = self.signature()
        self.overlay.rows = self.rows
        self.overlay.refresh(self.note())
        self.last.setText("ครั้งล่าสุด: " + summary(self.rows))

    def signature(self):
        return sorted((r["hit"].col, r["hit"].row, *r["hit"].names) for r in self.rows if not r["hit"].deferred)

    def note(self):
        """บรรทัดจางใต้ตาราง ให้รู้ว่าสแกนเสร็จแล้วแม้รอบนี้ไม่มีอะไร"""
        out = [f"สุ่มแล้ว {self.stats.count} ครั้ง"] if self.stats.count else []
        lim, odd = self.cfg["roll_limit"], sum(r["tier"] == "unknown" and not r["hit"].deferred for r in self.rows)
        if out and lim and self.stats.count >= lim:
            out[0] += f" ครบงบ {lim} แล้ว"
        if not worth(self.rows):
            out.append(f"ไม่มีของ {self.cfg['min_chaos']:g}c ขึ้นไป")
        if odd:
            out.append(f"ไม่รู้จัก {odd} ชิ้น")
        twin = {r["name"] for r in self.rows if r["tier"] == "twin" and not r["hit"].deferred}
        if twin:                                     # แยกจากรูปไม่ได้ บอกชื่อไว้ ไม่ขึ้นราคาบนตัวของ
            out.append("ดูชื่อเอง: " + ", ".join(sorted(twin)[:2]) + (f" +{len(twin) - 2}" if len(twin) > 2 else ""))
        if self.db:
            out.append(f"ราคาเช็ค {datetime.fromtimestamp(self.db.data['ts']):%H:%M}")
        out.append(f"v{VERSION}")                    # เห็นในเกมเลยว่ากรอบนี้มาจากเวอร์ชันไหน
        line = "   •   ".join(out)
        if not self.cfg["show_state"]:
            return line
        go = losing(self.rows)
        wait = sum(r["hit"].state == "kept" and r["tier"] in GOOD for r in self.rows)
        first = "   ›   ".join(f"{n}. {r['name']} {r['label']}" + (" (สุดท้าย!)" if r["hit"].state == "last" else "")
                               for n, r in enumerate(go[:4], 1))
        if len(go) > 4:
            first += f"   +{len(go) - 4}"
        head = f"ผ่อนก่อน  {first}" if go else "ไม่มีของแพงที่จะหายรอบนี้"
        return head + (f"   |   รอได้ {wait} ชิ้น" if wait else "") + "\n" + line

    def disarm(self):
        self.armed = self.retry = False
        self.tap.stop()
        self.after.stop()

    def fire(self, auto=False):
        if self.busy:
            if auto:
                self.after.start(30)
            return
        rect, front = win.game_rect(self.cfg["window_title"])
        if not rect:
            self.last.setText(f"ไม่เจอหน้าต่างเกมชื่อ “{self.cfg['window_title']}”")
            return
        if not front:
            return
        if not self.matcher:
            self.overlay.show_message("กำลังโหลดราคา รอสักครู่", rect[0] + rect[2] / 2, rect[1] + 40)
            return
        self.busy, self.since = True, time.monotonic()
        self.tap.stop()
        self.asked = (auto, self.turn)
        self.overlay.clear()
        # รอให้กรอบของรอบก่อนหายจากจอก่อนจับภาพ
        known = self.view[1] if auto and self.view and self.view[0] == rect else None
        QTimer.singleShot(0 if self.hidden_ok else 80, lambda: self.work.scan(rect, self.matcher, known))

    def judge(self, hits):
        rows = rank(hits, self.db, self.cfg)
        for r in rows:
            if r["tier"] == "check" and not self.cfg["show_same_art"]:
                r["tier"] = "twin"
        return rows

    def learn(self, auto, same, changed):
        """ปรับเวลารอหลังคลิกให้สั้นที่สุดที่ยังอ่านทัน"""
        wait = self.cfg["wait"]
        if same:
            self.stale, self.smooth = self.stale + 1, 0
            if self.stale >= 2:                      # ติดกันสองครั้ง น่าจะเร็วไปจริง
                wait += .15
        elif self.stale:
            if changed:                              # อ่านใหม่แล้วของเปลี่ยน = รอบก่อนอ่านเร็วไปแน่นอน
                self.cfg["wait_floor"] = max(self.cfg["wait_floor"], round(wait + .05, 2))
                wait += .2
            self.stale = 0
        elif auto:
            self.smooth += 1
            if self.smooth >= 5:
                self.smooth, wait = 0, wait - .05
        wait = round(min(1.5, max(wait, self.cfg["wait_floor"], .3)), 2)
        if wait != self.cfg["wait"]:
            self.wait.setValue(wait)

    def on_scan(self, res):
        self.busy = False
        rect, g, hits, shot = res
        auto, turn = self.asked
        if turn != self.turn:                        # มีการสุ่มใหม่ระหว่างที่ยังคิดไม่เสร็จ
            return
        if not g:
            self.fails += 1
            self.last.setText("ครั้งล่าสุด: ไม่เจอหน้า Ritual บนจอ")
            if not auto or self.fails >= 3:          # พลาดครั้งเดียวไม่เลิก ยังตามการสุ่มครั้งต่อไป
                self.disarm()
            else:
                self.retry = True
            if not auto:
                why = ("จับภาพเกมไม่ได้ ตั้งเกมเป็น Windowed Fullscreen" if self.work.dark
                       else "ไม่เจอตาราง Ritual เลื่อนเมาส์ออกจากตารางแล้วกดใหม่")
                self.last.setText("ครั้งล่าสุด: " + why)
                self.overlay.show_message(why, rect[0] + rect[2] / 2, rect[1] + 40, 3)
            return
        self.fails = 0
        rows = self.judge(hits)
        self.grid = (rect[0] + g.x, rect[1] + g.y, g.pitch)
        self.armed = True
        self.rows, self.view = rows, (rect, g)
        sig, before = self.signature(), self.sig
        same, self.sig = auto and bool(sig) and sig == before, sig
        self.learn(auto, same, sig != before)
        if not same:
            self.record(rows, shot)
        # คลิกแล้วของยังเหมือนเดิม แปลว่าอ่านเร็วไป ไม่อ่านซ้ำเอง บอกผู้ใช้แทน
        self.retry = same
        note = f"ของยังเหมือนรอบก่อน กด {self.cfg['hotkey']} หรือคลิกช่องว่างเพื่ออ่านใหม่" if same else ""
        if auto and self.clicked_at:
            log(f"click to result {time.perf_counter() - self.clicked_at:.2f}s wait={self.cfg['wait']} same={same}")
        self.overlay.show_rows(rows, *self.grid, self.cfg["show_seconds"], note or self.note(), self.cfg["show_state"])
        self.last.setText("ครั้งล่าสุด: " + (note or summary(rows)))
        if self.cfg["sound"] and not same:
            # เตือนโอกาสสุดท้ายครั้งเดียวต่อชิ้น ไม่ดังซ้ำทุกครั้งที่สุ่ม
            last = {tuple(r["hit"].names) for r in rows if r["hit"].state == "last" and r["tier"] in GOOD}
            alert = ["last"] if self.cfg["show_state"] and last - self.last_told else []
            self.last_told = last
            self.player.play(alert + sounds_for(rows, self.pick_pack))

    # ---------- ทดลองกับไฟล์ ----------
    def try_file(self):
        if not self.matcher:
            return
        f, _ = QFileDialog.getOpenFileName(self, "เลือกภาพหน้า Ritual", "", "ภาพ (*.png *.jpg *.jpeg *.webp *.bmp)")
        if not f:
            return
        img = cv2.imdecode(np.fromfile(f, np.uint8), cv2.IMREAD_COLOR)
        pix = self.render(img) if img is not None else None
        if pix is None:
            self.last.setText("ไม่เจอหน้า Ritual ในภาพนี้")
            return
        d = QDialog(self)
        d.setWindowTitle("ผลจากไฟล์ภาพ")
        lab = QLabel()
        lab.setPixmap(pix.scaled(1100, 850, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        QVBoxLayout(d).addWidget(lab)
        d.exec()

    def render(self, img):
        g = None
        for h in dict.fromkeys((img.shape[0], 2160, 1440, 1080, 1600, 1200, 1800, 900)):   # ภาพอาจถูกครอปมา
            g = find_grid(img, screen_h=h)
            if g:
                break
        if not g:
            return None
        rows = self.judge(scan(img, g, self.matcher))
        self.last.setText("จากไฟล์ภาพ: " + summary(rows))
        return QPixmap.fromImage(self.draw(img, g.x, g.y, g.pitch, rows))

    def draw(self, img, gx, gy, pitch, rows):
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        q = QImage(rgb.tobytes(), rgb.shape[1], rgb.shape[0], rgb.shape[1] * 3, QImage.Format_RGB888).copy()
        p = QPainter(q)
        p.translate(gx, gy)
        paint(p, rows, pitch, .4)
        p.end()
        return q

    def closeEvent(self, e):
        self.overlay.clear()
        QApplication.quit()


def main():
    en = QLocale(QLocale.English, QLocale.UnitedStates)      # เลขอารบิกเสมอ แม้ Windows ตั้งเป็นเลขไทย
    en.setNumberOptions(QLocale.OmitGroupSeparator)
    QLocale.setDefault(en)
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    # เปิดซ้อนสองตัวแล้วเสียงกับกรอบจะทับกัน ล็อกไว้ที่เดียวทั้งเครื่อง แม้แตก zip ไว้คนละโฟลเดอร์
    temp = QStandardPaths.writableLocation(QStandardPaths.TempLocation)
    lock = QLockFile(str(Path(temp) / "poe2-ritual-overlay.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, "PoE2 Ritual Overlay", "โปรแกรมเปิดอยู่แล้ว ดูที่แถบงานด้านล่าง")
        return
    while win.old_copy():                            # ตัวก่อน 3.5 ไม่รู้จักล็อกนี้ ต้องดูจากหน้าต่าง
        ask = ("มีโปรแกรมเวอร์ชันเก่าเปิดค้างอยู่ มันจะวาดกรอบแบบเก่าทับ เช่น ทำของที่ผ่อนแล้วให้มืด"
               "\n\nปิดหน้าต่าง PoE2 Ritual Overlay ตัวเก่าก่อน แล้วกด Retry")
        if QMessageBox.warning(None, "PoE2 Ritual Overlay", ask, QMessageBox.Retry | QMessageBox.Ignore) != QMessageBox.Retry:
            break
    import faulthandler
    fault = open(DATA / "fault.txt", "w")            # ต้องเปิดค้างไว้ตลอด
    faulthandler.enable(fault)
    w = Main()
    w.show()
    sys.excepthook = lambda *a: log("".join(traceback.format_exception(*a)))    # เปิดขึ้นแล้ว error ย่อยจดลง log พอ
    code = app.exec()
    w.work.net.shutdown(wait=False, cancel_futures=True)
    w.work.cpu.shutdown(wait=False, cancel_futures=True)
    lock.unlock()                                    # ปล่อยก่อน ตัวใหม่จะได้เปิดได้
    if w.relaunch:
        updater.restart(HERE)
    os._exit(code)


if __name__ == "__main__":
    main()
