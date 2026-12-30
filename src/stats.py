"""สมุดสถิติ: จดของที่ Ritual เสนอในแต่ละรอบ ใช้ผลสแกนที่มีอยู่แล้ว ไม่อ่านจอเพิ่ม"""
import csv
import json
import random
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

RECENT = 20          # รอบล่าสุดที่ใช้วัดดวง
NEED = 60            # ต้องมีประวัติก่อนหน้านั้นอย่างน้อยเท่านี้ถึงจะเทียบได้
RANKS = ((5, "ราชาเกลือ"), (20, "เกลือทะเล"), (40, "เค็มนิดๆ"), (60, "ดวงปกติ"), (80, "เริ่มหวาน"),
         (95, "ดวงดี"), (101, "ลูกรักเทพ Ritual"))


class Stats:
    def __init__(self, folder, log=print):
        self.file, self.log = Path(folder) / "history.jsonl", log
        self.start = time.time()
        self.rolls = []
        self.seen = None                 # ของในรอบล่าสุด ใช้กันจดซ้ำ
        self.count = 0                   # สุ่มใหม่ไปกี่ครั้งในหน้านี้
        try:
            for line in self.file.read_text("utf-8").splitlines():
                try:
                    r = json.loads(line)
                    r["v"], r["ts"], r["items"]
                    self.rolls.append(r)
                except (ValueError, KeyError, TypeError):
                    pass                 # บรรทัดที่เขียนไม่จบตอนเครื่องดับ
        except FileNotFoundError:
            pass

    def add(self, rows, reroll, league="", keep=True):
        """จดหนึ่งรอบ  reroll = คลิกสุ่มไปกี่ครั้งตั้งแต่รอบก่อน (คลิกรัวจะอ่านแค่ครั้งสุดท้าย)  คืน True ถ้าเป็นรอบใหม่จริง (กดสแกนซ้ำหน้าเดิมไม่นับ)"""
        fresh = [r for r in rows if not r["hit"].deferred]
        key = {(r["hit"].col, r["hit"].row, *r["hit"].names[:1]) for r in fresh}
        if self.seen is not None and not reroll and key <= self.seen:
            return False
        self.count = self.count + reroll if reroll else 0
        self.seen = key
        if not keep:
            return True
        items = [[r["name"].split(" (")[0], round(r["v"], 5), r["tier"]] for r in fresh if r["v"] is not None]
        rec = {"ts": round(time.time()), "league": league, "reroll": bool(reroll),
               "v": round(sum(i[1] for i in items), 5), "items": items}
        self.rolls.append(rec)
        try:
            with self.file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError as e:
            self.log(f"จดสถิติไม่ได้: {e}")
        return True

    def pick(self, scope):
        since = {"session": self.start, "all": 0,
                 "day": datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()}[scope]
        return [r for r in self.rolls if r["ts"] >= int(since)]

    @staticmethod
    def report(rolls, t1, t2):
        """นับจากราคาที่จดไว้ เปลี่ยนเกณฑ์ทีหลังก็คิดย้อนให้"""
        good = [i for r in rolls for i in r["items"] if i[1] >= t1]
        top = [max((i[1] for i in r["items"]), default=0) for r in rolls]
        dry = next((n for n, v in enumerate(reversed(top)) if v >= t2), len(top))
        return {"n": len(rolls), "open": sum(not r["reroll"] for r in rolls),
                "avg": sum(r["v"] for r in rolls) / len(rolls) if rolls else 0,
                "jackpot": sum(v >= t2 for v in top), "hit": sum(v >= t1 for v in top), "dry": dry,
                "best": sorted(good, key=lambda i: -i[1])[:5], "often": Counter(i[0] for i in good).most_common(5)}

    def luck(self):
        """ดวง 20 รอบล่าสุดเทียบกับประวัติของตัวเอง: สุ่มหยิบ 20 รอบจากอดีตหลายๆ ครั้ง แล้วดูว่าแพ้หรือชนะกี่ %"""
        old, new = self.rolls[:-RECENT], self.rolls[-RECENT:]
        if len(old) < NEED:
            return None, NEED + RECENT - len(self.rolls)
        now, pool, rnd = sum(r["v"] for r in new), [r["v"] for r in old], random.Random(len(self.rolls))
        sims = [sum(rnd.choices(pool, k=RECENT)) for _ in range(2000)]
        pct = 100 * sum((s < now) + .5 * (s == now) for s in sims) / len(sims)
        return pct, next(t for top, t in RANKS if pct < top)

    def export(self, path):
        with open(path, "w", newline="", encoding="utf-8-sig") as f:       # utf-8-sig ให้ Excel อ่านไทยออก
            w = csv.writer(f)
            w.writerow(["เวลา", "ลีก", "แบบ", "มูลค่ารวม (div)", "ไอเทม", "ราคา (div)", "ระดับ"])
            for r in self.rolls:
                head = [datetime.fromtimestamp(r["ts"]).strftime("%Y-%m-%d %H:%M:%S"), r.get("league", ""),
                        "สุ่มใหม่" if r["reroll"] else "เปิดหน้า", r["v"]]
                for i in r["items"] or [["", "", ""]]:
                    w.writerow(head + list(i))
