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
ENGINE = f"katago-{VERSION}-eigen-windows-x64.zip"
CUDA_ENGINE = f"katago-{VERSION}-cuda12.1-cudnn8.9.7-windows-x64.zip"
NETWORK = "g170e-b20c256x2-s5303129600-d1228401921.bin.gz"
BASE = "https://github.com/lightvector/KataGo/releases/download"
SOURCES = {
    ENGINE: ("v1.16.3", "268416977535721b29d62594170bd320265a699ac2c86f48712cd0f0a799bbe0"),
    CUDA_ENGINE: ("v1.16.3", "34ec13f6c6bb75a19fbbb2f9e40d80811adaf8250c1b67a47b11198036ddedb7"),
    NETWORK: ("v1.4.5", "7c8a84ed9ee737e9c7e741a08bf242d63db37b648e7f64942f3a8b1b5101e7c2"),
}


def _download(name):
    tag, expected = SOURCES[name]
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
    if digest != expected:
        raise ValueError(f"{name} 校验失败，请检查下载文件")
    return path, {"source": url, "sha256": digest}


def _extract_engine(archive_path, executable_name):
    with ZipFile(archive_path) as archive:
        for item in archive.infolist():
            filename = Path(item.filename).name
            if filename == "katago.exe":
                target = ASSETS / executable_name
            elif filename.lower().endswith(".dll") or "license" in filename.lower():
                target = ASSETS / filename
            else:
                continue
            with archive.open(item) as src, target.open("wb") as dest:
                shutil.copyfileobj(src, dest)


def install():
    ASSETS.mkdir(parents=True, exist_ok=True)
    records = {}
    cpu, records[ENGINE] = _download(ENGINE)
    _extract_engine(cpu, "katago.exe")
    try:
        cuda, records[CUDA_ENGINE] = _download(CUDA_ENGINE)
        _extract_engine(cuda, "katago-cuda.exe")
    except (OSError, ValueError) as error:
        print(f"CUDA 引擎未安装，本机将回退 CPU：{error}", flush=True)
    _, records[NETWORK] = _download(NETWORK)
    (ASSETS / "sources.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
    print(ASSETS)


if __name__ == "__main__":
    install()
