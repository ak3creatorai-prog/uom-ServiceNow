"""Server-side private Supabase Storage transport. Never expose the secret key."""
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from flask import current_app

class StorageError(Exception):
    pass


def _config():
    cfg = current_app.config
    base, key = cfg.get("SUPABASE_URL", ""), cfg.get("SUPABASE_SECRET_KEY", "")
    bucket = cfg.get("SUPABASE_ATTACHMENTS_BUCKET", "incident-attachments")
    if not base or not key or not bucket:
        raise StorageError("Storage configuration missing")
    return base.rstrip("/"), key, bucket


def _request(method, path, data=None, content_type=None):
    base, key, bucket = _config()
    url = base + "/storage/v1/object/" + quote(bucket, safe="") + "/" + path
    headers = {"apikey": key, "Authorization": "Bearer " + key}
    if content_type:
        headers["Content-Type"] = content_type
    req = Request(url, data=data, method=method, headers=headers)
    try:
        with urlopen(req, timeout=35) as response:
            return response.read()
    except (HTTPError, URLError, TimeoutError) as exc:
        raise StorageError("Private storage request failed") from exc


def upload_private(path, content, content_type):
    _request("POST", quote(path, safe="/"), content, content_type)


def download_private(path):
    return _request("GET", quote(path, safe="/"))


def remove_private(path):
    # Supabase Storage supports DELETE /object/{bucket}/{path}.
    return _request("DELETE", quote(path, safe="/"))
