"""เสียงเตือน: เสียงในตัว และไฟล์ .wav / .mp3 ที่ผู้ใช้เลือกเอง"""
import shutil
import wave
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QTimer

import win

RATE = 44100
EVENTS = {"belt": "เข็มขัดแพง (ชมพู)", "omen": "Omen (ขาวแดง)", "p1": "ของอื่น 1 div+ (ฟ้า)",
          "p2": "ของอื่น 5 div+ (ม่วง)", "p3": "ของอื่น 10 div+ (ส้ม)",
          "last": "โอกาสสุดท้าย (กรอบแดงของเกม)"}


def _tone(hz, sec, kind):
    t = np.arange(int(RATE * sec)) / RATE
    if kind == "bell":                               # ระฆัง ใช้กับ omen เท่านั้น
        parts = ((1, 1, 1), (2.76, .45, 1.8), (5.4, .2, 3))
        x = sum(a * np.sin(2 * np.pi * hz * m * t) * np.exp(-t * d * 5) for m, a, d in parts)
    else:
        x = (np.sin(2 * np.pi * hz * t) + .3 * np.sin(4 * np.pi * hz * t)) * np.exp(-t * 3.5 / sec)
    return x * np.minimum(1, t / .004) * np.minimum(1, (sec - t) / .01)


def _tune(notes, kind="chime"):
    """notes: [(ความถี่, เริ่มวินาทีที่, ยาวกี่วินาที)]"""
    x = np.zeros(int(RATE * max(s + d for _, s, d in notes)) + 1)
    for hz, start, sec in notes:
        y, i = _tone(hz, sec, kind), int(start * RATE)
        x[i:i + len(y)] += y
    return x / np.abs(x).max()


def _write(path, x, rate=RATE, channels=1):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.clip(x, -32000, 32000).astype("<i2").tobytes())


def import_file(src, folder):
    """คัดลอกไฟล์ที่เลือกมาเก็บไว้กับโปรแกรม ย้ายไฟล์ต้นทางทีหลังก็ยังใช้ได้"""
    src, folder = Path(src), Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    dst = folder / src.name
    n = 1
    while dst.exists() and dst.read_bytes() != src.read_bytes():
        dst = folder / f"{src.stem}-{n}{src.suffix}"
        n += 1
    if not dst.exists():
        shutil.copyfile(src, dst)
    return dst


class Player(QObject):
    def __init__(self, data, log, parent=None):
        super().__init__(parent)
        self.data, self.log, self.volume, self.custom, self.pack = Path(data), log, 60, {}, {}
        self.queue = []
        self.next = QTimer(self, singleShot=True, timeout=self._step)

    def setup(self, volume, custom, pack=None):
        """custom = ไฟล์ที่ผู้ใช้เลือกเอง มาก่อน pack = ชุดเสียงของโปรแกรม"""
        self.volume, self.custom, self.pack = volume, dict(custom), dict(pack or {})
        k = .75 * 32000 * volume / 100
        for name, x in {
            # เสียงเลเวลอัปแต่งเอง: คอร์ดไล่ขึ้นสองช่วง ปิดด้วยประกายระฆัง
            "belt": np.concatenate([.9 * _tune([(587, 0, .4), (740, .05, .4), (880, .1, .45), (698, .3, .4), (880, .35, .4),
                                                (1047, .4, .45), (784, .62, 1.0), (988, .66, 1.0), (1175, .7, 1.0),
                                                (1568, .74, 1.1)])[:int(RATE * 1.05)],
                                    .55 * _tune([(1568, 0, .5), (1976, .07, .5), (2349, .14, .9)], "bell")]),
            "last": .8 * _tune([(440, 0, .16), (330, .17, .16), (440, .36, .16), (330, .53, .3)]),
            "omen": _tune([(523, 0, .9), (784, .18, .9), (1047, .36, 1.1)], "bell"),
            "p1": .8 * _tune([(880, 0, .15), (1320, .12, .35)]),
            "p2": _tune([(784, 0, .14), (988, .11, .14), (1319, .22, .5)]),
            "p3": _tune([(784, 0, .15), (988, .12, .15), (1175, .24, .15), (1568, .36, .2), (1175, .52, .12),
                         (1568, .62, .6)]),
        }.items():
            _write(self.data / f"{name}.wav", x * k)

    def play(self, items):
        """items: ชื่อเหตุการณ์ หรือ path ของไฟล์ เล่นต่อกันตามลำดับ เสียงใหม่ตัดเสียงเก่า"""
        self.next.stop()
        self.queue = [items] if isinstance(items, str) else list(items)
        self._step()

    def path(self, item):
        if item in EVENTS:
            for f in (self.custom.get(item), self.pack.get(item)):
                if f and Path(f).exists():
                    return Path(f)
            return self.data / f"{item}.wav"
        return Path(item)

    def _step(self):
        if not self.queue:
            return
        p = self.path(self.queue.pop(0))
        try:
            ms = self._wav(p) if p.suffix.lower() == ".wav" else win.play_mci(p, self.volume)
        except Exception as e:
            self.log(f"เล่นเสียง {p.name} ไม่ได้: {e}")
            ms = 0
        if self.queue:
            self.next.start(min(int(ms), 4000) + 80)

    def _wav(self, p):
        ms = 1500
        if p.parent != self.data:                    # ไฟล์ของผู้ใช้: ปรับความดังตามที่ตั้งไว้
            try:
                with wave.open(str(p), "rb") as w:
                    ms = 1000 * w.getnframes() / w.getframerate()
                    if w.getsampwidth() == 2:
                        x = np.frombuffer(w.readframes(w.getnframes()), "<i2") * (self.volume / 100)
                        self.flip = not getattr(self, "flip", False)
                        q = self.data / f"_custom{int(self.flip)}.wav"
                        win.stop_sound()             # ปล่อยไฟล์ที่กำลังเล่นก่อนเขียนทับ
                        _write(q, x, w.getframerate(), w.getnchannels())
                        p = q
            except (wave.Error, EOFError):
                pass                                 # wav แบบอื่น ให้ Windows เล่นเอง
        else:
            with wave.open(str(p), "rb") as w:
                ms = 1000 * w.getnframes() / w.getframerate()
        win.play_wav(p)
        return ms
