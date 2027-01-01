"""จัดชุดเสียงที่ผู้ใช้ทุกคนจะได้ตอนกดอัปเดต (ต้องมี ffmpeg)
  add <ไฟล์เสียง> event:p2 | div:20 | chaos:50 | item:"Omen of Light"  [--name ชื่อ] [--all]
  rm  event:p2 | div:20 | chaos:50 | item:...
  ls
event: belt omen p1 p2 p3 last   --all = ให้ขั้นราคานี้ใช้กับเข็มขัดและ omen ด้วย
แก้เสร็จต้อง commit และ push โฟลเดอร์ sounds/"""
import argparse, hashlib, json, subprocess, sys, tempfile
from pathlib import Path

D = Path(__file__).resolve().parent.parent / "sounds"
M = D / "sounds.json"
EVENTS = "belt omen p1 p2 p3 last".split()


def convert(src):
    """wav 16 บิต ยาวไม่เกิน 8 วินาที ตัดความเงียบหน้าเสียง และปรับให้ดังเท่ากันทุกไฟล์"""
    with tempfile.TemporaryDirectory() as t:
        o = Path(t) / "o.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-vn", "-af",
                        "silenceremove=start_periods=1:start_threshold=-50dB,atrim=0:8,loudnorm=I=-16:TP=-1.5:LRA=11",
                        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", "-map_metadata", "-1", "-fflags", "+bitexact",
                        str(o)], check=True)
        return o.read_bytes()


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = a.add_subparsers(dest="do", required=True)
    p = s.add_parser("add"); p.add_argument("file"); p.add_argument("slot"); p.add_argument("--name"); p.add_argument("--all", action="store_true")
    s.add_parser("rm").add_argument("slot")
    s.add_parser("ls")
    a = a.parse_args()
    d = json.loads(M.read_text("utf-8")) if M.exists() else {"v": 0, "events": {}, "prices": [], "items": {}}
    if a.do != "ls":
        kind, _, key = a.slot.partition(":")
        if kind not in ("event", "div", "chaos", "item") or not key or kind == "event" and key not in EVENTS:
            sys.exit("ช่องเสียงไม่ถูกต้อง")
        if kind in ("div", "chaos"):
            had = len(d["prices"])
            d["prices"] = [x for x in d["prices"] if x.get(kind) != float(key)]
            had -= len(d["prices"])
        else:
            had = d["events" if kind == "event" else "items"].pop(key, None)
        if a.do == "rm" and not had:
            sys.exit("ไม่มีเสียงในช่องนี้")
        if a.do == "add":
            b = convert(a.file)
            sha = hashlib.sha256(b).hexdigest()
            x = {"file": sha[:16] + ".wav", "sha256": sha, "name": a.name or Path(a.file).stem}
            D.mkdir(exist_ok=True)
            (D / x["file"]).write_bytes(b)
            if kind in ("div", "chaos"):
                d["prices"] = sorted(d["prices"] + [{kind: float(key), "all": a.all, **x}], key=lambda y: ("div" in y, y.get("div", y.get("chaos"))))
            else:
                d["events" if kind == "event" else "items"][key] = x
        d["v"] += 1
        M.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", "utf-8")
        used = {x["file"] for x in (*d["events"].values(), *d["prices"], *d["items"].values())}
        for f in D.glob("*.wav"):
            if f.name not in used:
                f.unlink()
    print(json.dumps(d, ensure_ascii=False, indent=1))


main()
