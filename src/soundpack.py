"""ชุดเสียงของโปรแกรม เก็บแยกจากตัวโปรแกรมที่ sounds/ ใน GitHub  ได้เสียงใหม่โดยไม่ต้องลงโปรแกรมใหม่
sounds.json: {"v": เลขชุด, "events": {"p1": S}, "prices": [{"chaos" หรือ "div": ราคาขั้นต่ำ, "all": bool, **S}], "items": {"ชื่ออังกฤษ": S}}
S = {"file": ชื่อไฟล์, "sha256": ..., "name": ชื่อที่โชว์}"""
import hashlib
import json
import math
import os
import re
from pathlib import Path

import updater
from sounds import EVENTS

FILE = re.compile(r"[A-Za-z0-9_-]{1,60}\.(?:wav|mp3)")
MAX_FILE, MAX_FILES = 4_000_000, 60


class PackError(Exception):
    pass


def _audio(name, b):
    if name.endswith(".wav"):
        return b[:4] == b"RIFF" and b[8:12] == b"WAVE"
    return b[:3] == b"ID3" or len(b) > 2 and b[0] == 0xFF and b[1] & 0xE0 == 0xE0


def _sound(s):
    if not FILE.fullmatch(s["file"]) or not re.fullmatch(r"[0-9a-f]{64}", s["sha256"]):
        raise ValueError("ชื่อไฟล์หรือ sha256 ผิดรูปแบบ")
    return {"file": s["file"], "sha256": s["sha256"], "name": str(s.get("name") or s["file"])[:60]}


def parse(text):
    """ตรวจรายการเสียง ถ้ามีอะไรผิดรูปแบบไม่รับทั้งชุด"""
    try:
        d = json.loads(text)
        out = {"v": int(d["v"]), "events": {}, "prices": [], "items": {}}
        for k, s in d.get("events", {}).items():
            if k in EVENTS:                          # เหตุการณ์ที่เวอร์ชันนี้ยังไม่รู้จัก ข้ามไป
                out["events"][k] = _sound(s)
        for s in d.get("prices", []):
            unit = "div" if "div" in s else "chaos"
            n = float(s[unit])
            if not math.isfinite(n) or n < 0:
                raise ValueError("ราคาผิด")
            out["prices"].append({unit: n, "all": bool(s.get("all")), **_sound(s)})
        for k, s in d.get("items", {}).items():
            out["items"][str(k)[:80]] = _sound(s)
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise PackError(f"รายการเสียงเสีย: {e}") from e
    if len({s["file"] for s in _all(out)}) > MAX_FILES:
        raise PackError("ชุดเสียงใหญ่ผิดปกติ")
    return out


def _all(d):
    return [*d["events"].values(), *d["prices"], *d["items"].values()]


def remote(repo):
    """รายการเสียงล่าสุดบน GitHub  None = repo นี้ไม่มีชุดเสียง"""
    try:
        return parse(updater._fetch(f"https://raw.githubusercontent.com/{repo}/main/sounds/sounds.json", 200_000))
    except updater.UpdateError as e:
        if getattr(e.__cause__, "code", 0) == 404:
            return None
        raise


class Pack:
    """ชุดเสียงที่อยู่ในเครื่อง"""
    def __init__(self, folder):
        self.folder = Path(folder)
        self.d = {"v": 0, "events": {}, "prices": [], "items": {}}
        try:
            self.d = parse((self.folder / "pack.json").read_text("utf-8"))
        except (OSError, PackError, UnicodeDecodeError):
            pass

    def path(self, s):
        p = self.folder / s["file"]
        return p if p.exists() else None

    def behind(self, d):
        """ของบน GitHub ต่างจากในเครื่อง หรือไฟล์ในเครื่องหาย"""
        return d is not None and (d != self.d or any(not self.path(s) for s in _all(d)))

    def install(self, repo, d):
        """โหลดเฉพาะไฟล์ที่ยังไม่มี ครบและตรงทุกไฟล์แล้วค่อยสลับชุด ถ้าพลาดกลางทางชุดเดิมยังอยู่"""
        self.folder.mkdir(parents=True, exist_ok=True)
        want = {s["file"]: s["sha256"] for s in _all(d)}
        for name, sha in want.items():
            p = self.folder / name
            if p.exists() and hashlib.sha256(p.read_bytes()).hexdigest() == sha:
                continue
            b = updater._fetch(f"https://raw.githubusercontent.com/{repo}/main/sounds/{name}", MAX_FILE)
            if hashlib.sha256(b).hexdigest() != sha or not _audio(name, b):
                raise PackError(f"ไฟล์เสียง {name} ไม่ตรงกับรายการ รอสัก 5 นาทีแล้วลองใหม่")
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(b)
            os.replace(tmp, p)
        tmp = self.folder / "pack.tmp"
        tmp.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
        os.replace(tmp, self.folder / "pack.json")
        for p in self.folder.iterdir():              # เก็บกวาดเสียงที่ชุดใหม่ไม่ใช้แล้ว
            if p.suffix in (".wav", ".mp3") and p.name not in want:
                try:
                    p.unlink()
                except OSError:
                    pass                             # กำลังเล่นอยู่ รอบหน้าค่อยลบ

    def events(self):
        return {k: str(self.path(s)) for k, s in self.d["events"].items() if self.path(s)}

    def pick(self, row, rate):
        """เสียงเฉพาะชิ้นนี้: ชื่อไอเทมก่อน แล้วขั้นราคาสูงสุดที่ถึง  None = ใช้เสียงตามสี"""
        s = {k.lower(): s for k, s in self.d["items"].items()}.get(row["name"].lower())
        if not s:
            got = [(s["div"] if "div" in s else s["chaos"] / rate, s) for s in self.d["prices"]
                   if (s["all"] or row["tier"] not in ("belt", "omen")) and ("div" in s or rate)]
            got = [x for x in got if row["v"] >= x[0]]
            s = max(got, key=lambda x: x[0])[1] if got else None
        p = self.path(s) if s else None
        return str(p) if p else None
