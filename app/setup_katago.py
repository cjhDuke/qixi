"""从官方发布页下载 Windows 引擎及预训练网络。"""
import hashlib
import json
import shutil
import urllib.request
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "models" / "katago"
VERSION = "v1.16.3"
ENGINE = f"katago-{VERSION}-opencl-windows-x64.zip"
NETWORK = "g170e-b20c256x2-s5303129600-d1228401921.bin.gz"
BASE = "https://github.com/lightvector/KataGo/releases/download"


def install():
    ASSETS.mkdir(parents=True, exist_ok=True)
    records = {}
    for tag, name in [(VERSION, ENGINE), ("v1.4.5", NETWORK)]:
        path = ASSETS / name
        url = f"{BASE}/{tag}/{name}"
        if not path.exists():
            tmp = path.with_suffix(".part")
            print(f"下载 {name}", flush=True)
            with urllib.request.urlopen(url, timeout=90) as response, tmp.open("wb") as out:
                shutil.copyfileobj(response, out)
            tmp.replace(path)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        expected = {ENGINE: "de59ee8473be6a61d1293556170418cebdc99d03a49c9985fdad328a21520dcc",
                    NETWORK: "7c8a84ed9ee737e9c7e741a08bf242d63db37b648e7f64942f3a8b1b5101e7c2"}
        if digest != expected[name]:
            raise ValueError(f"{name} 校验失败，请检查下载文件")
        records[name] = {"source": url, "sha256": digest}
    with ZipFile(ASSETS / ENGINE) as archive:
        for item in archive.infolist():
            filename = Path(item.filename).name
            if filename == "katago.exe" or filename.lower().endswith(".dll") or "license" in filename.lower():
                with archive.open(item) as src, (ASSETS / filename).open("wb") as dest:
                    shutil.copyfileobj(src, dest)
    (ASSETS / "sources.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    print(ASSETS)


if __name__ == "__main__":
    install()
