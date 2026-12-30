"""ราคาและไอคอนจาก poe.ninja เก็บไว้ในเครื่อง เว็บคำนวณราคาใหม่ราวชั่วโมงละครั้ง
จึงถามทุก 15 นาทีว่าเปลี่ยนหรือยัง (ETag) หมวดที่ยังไม่เปลี่ยนไม่ต้องโหลดซ้ำ"""
import base64
import hashlib
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

API = "https://poe.ninja/poe2/api/economy"
UA = "poe2-ritual-overlay/1.0 (+https://github.com/nqno-3111/poe2-ritual-overlay)"
ICON_HOSTS = ("assets.poe.ninja", "web.poecdn.com", "poe.ninja")
MAX_AGE = 870
EXCHANGE = ["Ritual", "Idols", "Currency", "Fragments", "Abyss", "Breach", "Delirium",
            "Essences", "SoulCores", "Runes", "Expedition", "UncutGems", "LineageSupportGems",
            "Verisium", "Forgemarks"]
UNIQUES = ["UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueFlasks",
           "UniqueCharms", "UniqueJewels", "UniqueTablets", "PrecursorTablets"]


def _get(url, limit=30_000_000, tries=3, head=None, meta=False):
    """ลองซ้ำเมื่อเน็ตสะดุดหรือเซิร์ฟเวอร์ให้รอ"""
    req = urllib.request.Request(url, headers=head or {"User-Agent": UA})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read(limit)
                return (body, r.headers.get("ETag") or "") if meta else body
        except urllib.error.HTTPError as e:
            if n == tries - 1 or e.code not in (408, 429, 500, 502, 503, 504):
                raise
        except (OSError, http.client.HTTPException):
            if n == tries - 1:
                raise
        time.sleep((1, 3, 6)[n])


def _write(path, data):
    """เขียนให้เสร็จก่อนค่อยสลับ ปิดเครื่องกลางคันแล้วไฟล์ไม่เสีย"""
    tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _api(path, **q):
    return json.loads(_get(f"{API}{path}" + ("?" + urllib.parse.urlencode(q) if q else "")))


class Same(Exception):
    """เว็บตอบว่าราคายังไม่เปลี่ยนจากที่มีอยู่"""


def _overview(path, tag, **q):
    """คืน (ข้อมูล, ETag)  ส่ง ETag เดิมไปด้วย ถ้าราคาไม่เปลี่ยนเว็บจะตอบสั้นๆ แทนการส่งทั้งก้อน"""
    head = {"User-Agent": UA, **({"If-None-Match": tag} if tag else {})}
    url = f"{API}{path}?" + urllib.parse.urlencode(q)
    try:
        body, etag = _get(url, head=head, meta=True)
    except urllib.error.HTTPError as e:
        if e.code == 304:
            raise Same from None
        raise
    return json.loads(body), etag


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _icon_ok(url):
    u = urllib.parse.urlparse(url or "")
    return u.scheme == "https" and u.hostname in ICON_HOSTS


def icon_cells(url):
    """ลิงก์ไอคอน unique ของ poecdn ฝังขนาด w,h (จำนวนช่อง) ไว้ใน base64"""
    try:
        seg = url.split("/image/")[1].split("/")[0]
        meta = json.loads(base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)))[2]
        w, h = int(meta.get("w", 1)), int(meta.get("h", 1))
        return (w, h) if 1 <= w <= 4 and 1 <= h <= 4 else (1, 1)
    except Exception:
        return 1, 1


def parse_exchange(d):
    meta = {i["id"]: i for i in d.get("items", [])}
    for ln in d.get("lines", []):
        it, v = meta.get(ln.get("id")), _num(ln.get("primaryValue"))
        if not it or v is None:
            continue
        url = it.get("image") or it.get("icon") or ""
        if url.startswith("/"):
            url = "https://web.poecdn.com" + url
        vol = _num(ln.get("volumePrimaryValue"))
        yield {"name": it.get("name", ln["id"]), "v": v, "lo": v, "hi": v, "icon": url, "w": 1, "h": 1,
               "unique": False, "n": vol or 0, "thin": vol is not None and v >= .5 and vol < 2 * v}


def parse_uniques(d):
    groups = {}
    for ln in d.get("lines", []):
        if ln.get("icon") and _num(ln.get("primaryValue")) is not None:
            groups.setdefault(ln["icon"], []).append(ln)
    for url, lines in groups.items():
        pool = [x for x in lines if not x.get("corrupted")] or lines
        # รูปเดียวกันอาจมีหลายฐาน เช่น Runemastered ซึ่งแพงกว่ามาก ใช้ตัวที่คนขายเยอะสุดเป็นหลัก
        main = max(pool, key=lambda x: _num(x.get("listingCount")) or 0)
        same = main.get("name")
        vals = [_num(x["primaryValue"]) for x in pool if x.get("name") != same] + [_num(main["primaryValue"])]
        w, h = icon_cells(url)
        yield {"name": same or "?", "v": _num(main["primaryValue"]), "lo": min(vals), "hi": max(vals),
               "icon": url, "w": w, "h": h, "unique": True, "n": _num(main.get("listingCount")) or 0,
               "thin": (_num(main.get("listingCount")) or 0) < 5}


class PriceDB:
    def __init__(self, folder):
        self.dir = Path(folder)
        self.icons = self.dir / "icons"
        self.icons.mkdir(parents=True, exist_ok=True)
        self.file = self.dir / "prices.json"
        self.data = {"ts": 0, "league": "", "ex": 0, "chaos": 0, "items": []}
        self.by_name = {}
        self.missing = 0

    # ---------- โหลด ----------
    def load(self, league="auto", force=False, log=print):
        try:
            self._use(json.loads(self.file.read_text("utf-8")))
        except Exception:
            pass
        d = self.data
        fresh = bool(d["items"]) and "tags" in d and 0 <= time.time() - d["ts"] < MAX_AGE and league in ("auto", d["league"])
        how = "cache"
        if force or not fresh or d.get("failed"):
            # หมวดที่พลาดรอบก่อนดึงใหม่เฉพาะหมวดนั้น หมวดที่ดีแล้วไม่ต้องดึงซ้ำ
            only = d.get("failed") if fresh and not force and all("cat" in i for i in d["items"]) else None
            try:
                new = self._download(league, log, only)
                _write(self.file, json.dumps(new, ensure_ascii=False).encode())
                self._use(new)
                how = "new"
            except Exception as e:
                if not d["items"]:
                    raise
                log(f"ต่อ poe.ninja ไม่ได้ ใช้ราคาเดิมไปก่อน ({e})")
                how = "old"
        self._get_icons(log)                         # เช็คทุกครั้ง เผื่อรอบก่อนปิดไปกลางทาง
        return how

    def _use(self, d):
        self.data = d
        self.by_name = {}
        for i in d["items"]:                         # ชื่อเดียวกันหลายรูปหรือหลายฐาน ใช้ราคาตัวที่คนขายเยอะสุด
            old = self.by_name.get(i["name"])
            if not old or i.get("n", 0) > old.get("n", 0):
                self.by_name[i["name"]] = i

    def _download(self, league, log, only=None):
        if league == "auto":
            league = _api("/leagues")[0]["id"]           # ตัวแรกคือลีกปัจจุบัน
        old = self.data if self.data["league"] == league else {"items": [], "ex": 0, "chaos": 0, "ts": 0}
        items, core, failed, tags, moved = [], {}, [], dict(old.get("tags") or {}), False
        tried = 0
        jobs = [(t, "/exchange/current/overview", parse_exchange) for t in EXCHANGE] + \
               [(t, "/stash/current/item/overview", parse_uniques) for t in UNIQUES]
        for n, (t, path, parse) in enumerate(jobs, 1):
            keep = [i for i in old["items"] if i.get("cat") == t]
            if only is not None and t not in only:
                items += keep
                continue
            log(f"กำลังดึงราคา {n}/{len(jobs)}: {t}")
            try:
                tried += 1
                d, tag = _overview(path, tags.get(t) if keep else "", league=league, type=t)
                c = d.get("core") or {}
                k = 1.0
                if c.get("primary", "divine") != "divine":   # แปลงทุกอย่างเป็น divine
                    k = _num((c.get("rates") or {}).get("divine")) or 0
                if not k:
                    raise ValueError("no divine rate")
                got = list(parse(d))
                for g in got:
                    g["cat"] = t
                    for f in ("v", "lo", "hi"):
                        g[f] *= k
                items += got
                moved = True
                tags[t] = tag
                if not core and k == 1.0:
                    core = c
            except Same:
                items += keep
            except Exception as e:
                if getattr(e, "code", 0) not in (400, 404):      # ลีกนี้ไม่มีหมวดนี้ ไม่ต้องลองซ้ำ
                    failed.append(t)
                items += keep                        # ใช้ราคาเดิมของหมวดนี้ ดีกว่าหายทั้งหมวด
                log(f"ข้าม {t}: {e}")
            time.sleep(.4)
        if not items or len(failed) == tried:
            raise RuntimeError("poe.ninja ไม่ส่งราคากลับมา")
        r = core.get("rates") or {}
        return {"ts": old["ts"] if only is not None else time.time(), "league": league,
                "ex": _num(r.get("exalted")) or old["ex"], "chaos": _num(r.get("chaos")) or old["chaos"],
                "items": items, "failed": failed, "tags": tags,
                "moved": time.time() if moved else old.get("moved") or old["ts"]}

    # ---------- ไอคอน ----------
    def icon_path(self, url):
        return self.icons / (hashlib.md5(url.encode()).hexdigest() + ".img")

    def _lacking(self):
        return sorted({i["icon"] for i in self.data["items"]
                       if _icon_ok(i["icon"]) and not self.icon_path(i["icon"]).exists()})

    def _get_icons(self, log):
        """โหลดไอคอนที่ขาด ตัวที่พลาดลองใหม่อีกรอบ ขาดตัวไหน = มองไม่เห็นไอเทมนั้น"""
        for attempt in range(3):
            todo = self._lacking()
            if not todo:
                break
            done = [0]

            def one(url):
                try:
                    b = _get(url, 2_000_000, 2)
                    if cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_UNCHANGED) is not None:
                        _write(self.icon_path(url), b)
                except Exception:
                    pass
                done[0] += 1
                if done[0] % 20 == 0 or done[0] == len(todo):
                    log(f"กำลังโหลดไอคอน {done[0]}/{len(todo)}" + (" (ครั้งแรกครั้งเดียว)" if not attempt else " (รอบเก็บตก)"))
                time.sleep(.05)
            with ThreadPoolExecutor(4) as ex:
                list(ex.map(one, todo))
        self.missing = len(self._lacking())

    def references(self):
        """รายการสำหรับ Matcher อ่านไฟล์แบบที่รองรับชื่อโฟลเดอร์ภาษาไทย"""
        out, seen = [], set()
        for i in self.data["items"]:
            p = self.icon_path(i["icon"])
            key = i["name"], i["icon"]
            if key in seen or not p.exists():
                continue
            b = p.read_bytes()
            im = cv2.imdecode(np.frombuffer(b, np.uint8), cv2.IMREAD_UNCHANGED) if b else None
            if im is None:
                p.unlink(missing_ok=True)            # ไฟล์เสีย ลบให้โหลดใหม่รอบหน้า
                self.missing += 1
                continue
            if im.ndim != 3:
                continue
            if im.shape[2] == 3:
                im = cv2.cvtColor(im, cv2.COLOR_BGR2BGRA)
            seen.add(key)
            out.append({"name": i["name"], "w": i["w"], "h": i["h"], "unique": i["unique"], "image": im})
        return out

    # ---------- แสดงราคา ----------
    def fmt(self, v):
        if v >= 1:
            return f"{v:.0f} div" if v >= 20 else f"{v:.1f} div"
        c = v * self.data["chaos"]
        if c >= 1:
            return f"{c:.0f}c" if c >= 10 else f"{c:.1f}c"
        ex = v * self.data["ex"]
        if ex >= 1:
            return f"{ex:.0f} ex"
        return "<1 ex" if self.data["ex"] else f"{v:.2f} div"
