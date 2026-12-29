"""One local animation. Only small metadata crosses the bridge during a preview."""
import base64
import binascii
import secrets
from pathlib import Path
from threading import Lock

LIMIT = 12 * 1024 * 1024
MIMES = {".gif": "image/gif", ".webp": "image/webp", ".mp4": "video/mp4", ".webm": "video/webm"}


def valid_header(ext, data):
    if ext == ".gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if ext == ".webp":
        return data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if ext == ".mp4":
        return data[4:8] == b"ftyp"
    return ext == ".webm" and data[:4] == b"\x1aE\xdf\xa3"


class UserMedia:
    def __init__(self, directory: Path):
        self.path = directory / "custom-animation.dat"
        self.lock = Lock()
        self._info = None
        if self.path.is_file():
            with self.path.open("rb") as f:
                name = f.readline(512).rstrip(b"\n").decode("utf8", errors="replace")
                if valid_header(Path(name).suffix.lower(), f.read(12)):
                    self._info = self._metadata(name)

    @staticmethod
    def _metadata(name):
        return {
            "name": name,
            "type": MIMES[Path(name).suffix.lower()],
            "url": "/__animation__/" + secrets.token_urlsafe(24),
        }

    def info(self):
        with self.lock:
            return self._info

    def replace(self, filename, encoded):
        ext = Path(filename).suffix.lower()
        if ext not in MIMES or not encoded or len(encoded) > LIMIT * 4 // 3:
            raise ValueError("请选择 12 MB 以内的 GIF、WebP、MP4 或 WebM 文件")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("无法读取动画文件") from exc
        if not valid_header(ext, data):
            raise ValueError("文件内容与扩展名不符")
        name = Path(filename).name.replace("\n", "").replace("\r", "")[-110:]
        with self.lock:
            tmp = self.path.with_suffix(".tmp")
            try:
                with tmp.open("wb") as f:
                    f.write(name.encode("utf-8") + b"\n")
                    f.write(data)
                tmp.replace(self.path)
            finally:
                tmp.unlink(missing_ok=True)
            self._info = self._metadata(name)

    def clear(self):
        with self.lock:
            self.path.unlink(missing_ok=True)
            self._info = None

    def read(self, url):
        with self.lock:
            if not self._info or url != self._info["url"]:
                return None
            with self.path.open("rb") as f:
                f.readline(512)
                return self._info["type"], f.read(LIMIT)
