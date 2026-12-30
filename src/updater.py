"""อัปเดตโปรแกรมจากไฟล์ zip หรือ GitHub  ไม่แตะ config.json กับโฟลเดอร์ data
ลำดับ: ตรวจไฟล์ → ลองเปิดในโฟลเดอร์ชั่วคราว → สำรองของเดิม → สลับไฟล์ ถ้าพังระหว่างทางจะคืนของเดิม"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

NAME = "PoE2-Ritual-Overlay"
FILE = re.compile(rf"{NAME}/([A-Za-z0-9_]+\.(?:py|bat|md|txt|json))")
MUST = {"main.py", "engine.py", "prices.py", "win.py", "START.bat", "requirements.txt", "config_default.json"}
LIMIT = 5_000_000
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class UpdateError(Exception):
    pass


def ver(text):
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


def read_zip(blob):
    """คืน (เวอร์ชัน, {ชื่อไฟล์: เนื้อหา}) รับเฉพาะไฟล์ชั้นเดียวของโปรแกรมนี้"""
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if sum(i.file_size for i in infos) > LIMIT:
                raise UpdateError("ไฟล์ใหญ่ผิดปกติ")
            files = {}
            for i in infos:
                m = FILE.fullmatch(i.filename)
                if not m or m[1] == "config.json":
                    raise UpdateError(f"มีไฟล์แปลกปลอม: {i.filename[:60]}")
                files[m[1]] = z.read(i)
    except (zipfile.BadZipFile, RuntimeError) as e:
        raise UpdateError("ไฟล์ zip เสียหรือโหลดไม่ครบ") from e
    if not MUST <= files.keys():
        raise UpdateError("ไฟล์นี้ไม่ใช่ตัวโปรแกรม หรือไฟล์ไม่ครบ")
    for n, b in files.items():
        if n.endswith(".py"):
            try:
                compile(b, n, "exec")
            except (SyntaxError, ValueError) as e:
                raise UpdateError(f"{n} เสีย") from e
    m = re.search(rb'^VERSION = "([\d.]+)"', files["main.py"], re.M)
    if not m:
        raise UpdateError("ไม่เจอเลขเวอร์ชัน")
    return m[1].decode(), files


def news(files, current):
    """รายการที่เปลี่ยนหลังเวอร์ชันที่ใช้อยู่ จาก CHANGES.txt"""
    out, keep = [], False
    for line in files.get("CHANGES.txt", b"").decode("utf-8", "replace").splitlines():
        if re.fullmatch(r"[\d.]+", line.strip()):
            keep = ver(line) > ver(current)
        if keep and line.strip():
            out.append(line)
    return "\n".join(out[:14])


def newest_zip(folders, current):
    """zip ของโปรแกรมที่เวอร์ชันใหม่สุดในโฟลเดอร์ที่ให้มา รวมชื่อแบบ "(1)" ที่เบราว์เซอร์เติมให้"""
    best = None
    for folder in folders:
        for p in Path(folder).glob(f"{NAME}*.zip"):
            try:
                if p.stat().st_size > LIMIT:
                    continue
                blob = p.read_bytes()
                v, _ = read_zip(blob)
            except (OSError, UpdateError):
                continue
            if ver(v) > ver(best[0] if best else current):
                best = v, blob, p.name
    return best


def _fetch(url, limit):
    req = urllib.request.Request(url, headers={"User-Agent": "poe2-ritual-overlay", "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            b = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        raise UpdateError("ยังไม่มีไฟล์อัปเดตใน repo นี้ หรือ repo ไม่ได้เป็น Public" if e.code == 404 else str(e)) from e
    if len(b) > limit:
        raise UpdateError("ไฟล์ใหญ่ผิดปกติ")
    return b


def clean_repo(text):
    """รับได้ทั้ง owner/repo และลิงก์เต็ม"""
    m = re.fullmatch(r"(?:https://github\.com/)?([A-Za-z0-9-]+/[A-Za-z0-9._-]+?)(?:\.git)?/?", text.strip())
    return m[1] if m else ""


def online(repo, current):
    """คืน (เวอร์ชัน, เนื้อ zip, ที่มา) ถ้า GitHub มีเวอร์ชันใหม่กว่า ไม่งั้น None"""
    base = f"https://raw.githubusercontent.com/{repo}/main/"
    info = json.loads(_fetch(base + "version.json", 20_000))
    if ver(str(info["version"])) <= ver(current):
        return None
    blob = _fetch(base + f"{NAME}.zip", LIMIT)
    if hashlib.sha256(blob).hexdigest() != info["sha256"]:
        raise UpdateError("ไฟล์บน GitHub กำลังเปลี่ยน รอสัก 5 นาทีแล้วลองใหม่")
    return str(info["version"]), blob, f"github.com/{repo}"


def trial(files, here):
    """ลองโหลดเวอร์ชันใหม่ในโฟลเดอร์ชั่วคราวก่อน ถ้าเปิดไม่ขึ้นจะไม่ติดตั้ง"""
    old = Path(here) / "requirements.txt"
    if not old.exists() or old.read_bytes() != files["requirements.txt"]:
        return                                   # ไลบรารีเปลี่ยน ต้องให้ START.bat ลงก่อนถึงจะลองได้
    with tempfile.TemporaryDirectory() as t:
        for n, b in files.items():
            (Path(t) / n).write_bytes(b)
        exe = Path(sys.executable)
        exe = exe.with_name("python.exe") if exe.name.lower() == "pythonw.exe" else exe
        try:
            r = subprocess.run([str(exe), "-c", "import main"], cwd=t, capture_output=True, timeout=90,
                               creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as e:
            raise UpdateError("เวอร์ชันใหม่เปิดไม่ขึ้น") from e
        if r.returncode:
            raise UpdateError("เวอร์ชันใหม่เปิดไม่ขึ้น: " + r.stderr.decode("utf-8", "replace").strip()[-200:])


def install(files, here, backup):
    """สำรองแล้วสลับไฟล์ทีละตัว ถ้าตัวไหนพลาดคืนทั้งหมด"""
    here, backup = Path(here), Path(backup)
    backup.mkdir(parents=True, exist_ok=True)
    old = {n: (here / n).read_bytes() if (here / n).exists() else None for n in files}
    with zipfile.ZipFile(backup / f"{NAME}.zip.tmp", "w", zipfile.ZIP_DEFLATED) as z:
        for p in here.iterdir():
            if p.is_file() and p.name != "config.json" and FILE.fullmatch(f"{NAME}/{p.name}"):
                z.write(p, f"{NAME}/{p.name}")
    os.replace(backup / f"{NAME}.zip.tmp", backup / f"{NAME}.zip")
    try:
        for n, b in files.items():
            tmp = here / (n + ".new")
            tmp.write_bytes(b)
            os.replace(tmp, here / n)
    except OSError as e:
        for n, b in old.items():
            try:
                (here / n).write_bytes(b) if b is not None else (here / n).unlink(missing_ok=True)
                (here / (n + ".new")).unlink(missing_ok=True)
            except OSError:
                pass
        raise UpdateError(f"เขียนไฟล์ไม่ได้ คืนของเดิมแล้ว ({e})") from e
    if old.get("requirements.txt") != files["requirements.txt"]:
        (here / ".venv" / "installed.txt").unlink(missing_ok=True)      # START.bat จะลงไลบรารีใหม่ให้


def restart(here):
    if sys.platform == "win32":
        os.startfile(str(Path(here) / "START.bat"))      # ให้ Windows เปิดเอง ใช้ได้แม้ชื่อโฟลเดอร์มีวงเล็บหรือเว้นวรรค
