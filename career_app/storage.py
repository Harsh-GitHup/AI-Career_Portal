"""Optional UploadThing storage backend for uploaded resume PDFs."""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os
from urllib.parse import urlparse

import requests
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import Storage

logger = logging.getLogger(__name__)

UPLOADTHING_PREPARE_URL = "https://api.uploadthing.com/v7/prepareUpload"
UPLOADTHING_ACCESS_URL = "https://api.uploadthing.com/v6/requestFileAccess"
UPLOADTHING_DELETE_URL = "https://api.uploadthing.com/v6/deleteFiles"


def parse_uploadthing_token(token: str) -> dict[str, str]:
    """Decode a base64-encoded UploadThing v7 UPLOADTHING_TOKEN JSON payload."""
    raw = (token or "").strip()
    if not raw:
        raise ImproperlyConfigured("UPLOADTHING_TOKEN is empty.")
    padded = raw + "=" * (-len(raw) % 4)
    try:
        decoded = base64.b64decode(padded).decode("utf-8")
        payload = json.loads(decoded)
    except Exception as exc:
        raise ImproperlyConfigured(
            "UPLOADTHING_TOKEN must be a valid base64-encoded JSON string."
        ) from exc

    api_key = str(payload.get("apiKey") or "").strip()
    app_id = str(payload.get("appId") or "").strip()
    if not api_key or not app_id:
        raise ImproperlyConfigured(
            "UPLOADTHING_TOKEN JSON must contain both 'apiKey' and 'appId'."
        )
    return {
        "apiKey": api_key,
        "appId": app_id,
    }


class UploadThingStorage(Storage):
    """Stores Django FileField uploads on UploadThing using UPLOADTHING_TOKEN."""

    def __init__(self, token: str | None = None, timeout: int = 30):
        self.token = (token or os.getenv("UPLOADTHING_TOKEN", "")).strip()
        creds = parse_uploadthing_token(self.token)
        self.api_key = creds["apiKey"]
        self.app_id = creds["appId"]
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "x-uploadthing-api-key": self.api_key,
        }

    def _save(self, name: str, content) -> str:
        content.seek(0)
        file_bytes = content.read()
        file_name = os.path.basename(name) or "resume.pdf"
        content_type = (
            getattr(content, "content_type", None)
            or mimetypes.guess_type(file_name)[0]
            or "application/pdf"
        )

        # Request a presigned upload target via UploadThing v7 prepareUpload
        meta_resp = requests.post(
            UPLOADTHING_PREPARE_URL,
            headers={**self._headers(), "Content-Type": "application/json"},
            json={
                "fileName": file_name,
                "fileSize": len(file_bytes),
                "fileType": content_type,
                "acl": "private",
            },
            timeout=self.timeout,
        )
        meta_resp.raise_for_status()
        meta = meta_resp.json()

        presigned_url = meta.get("url")
        file_key = meta.get("key") or meta.get("fileKey")
        if not presigned_url or not file_key:
            raise RuntimeError(
                f"UploadThing prepareUpload returned incomplete payload: {meta}"
            )

        fields = meta.get("fields")
        if isinstance(fields, dict) and fields:
            upload_resp = requests.post(
                presigned_url,
                data=fields,
                files={"file": (file_name, file_bytes, content_type)},
                timeout=self.timeout,
            )
        else:
            upload_resp = requests.put(
                presigned_url,
                data=file_bytes,
                headers={"Content-Type": content_type},
                timeout=self.timeout,
            )
        upload_resp.raise_for_status()

        ufs_url = meta.get("ufsUrl") or f"https://{self.app_id}.ufs.sh/f/{file_key}"
        logger.info("Uploaded file to UploadThing: key=%s url=%s", file_key, ufs_url)
        return str(file_key)

    def get_signed_url(self, name: str, expires_in: int = 300) -> str:
        """Request a short-lived signed download URL for a private UploadThing file key."""
        if not name:
            raise ValueError("File key is required to request a signed URL.")
        resp = requests.post(
            UPLOADTHING_ACCESS_URL,
            headers={**self._headers(), "Content-Type": "application/json"},
            json={"fileKey": name, "expiresIn": expires_in},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        payload = resp.json()
        signed_url = payload.get("url") or payload.get("signedUrl")
        if not signed_url:
            raise RuntimeError(
                f"UploadThing requestFileAccess returned no signed URL for {name}."
            )
        return str(signed_url)

    def url(self, name: str) -> str:
        if not name:
            return ""
        parsed = urlparse(name)
        if parsed.scheme in {"http", "https"}:
            return name
        return f"https://{self.app_id}.ufs.sh/f/{name.lstrip('/')}"

    def exists(self, name: str) -> bool:
        # UploadThing assigns unique server keys per upload, so collisions cannot overwrite files.
        return False

    def delete(self, name: str, raise_on_error: bool = False) -> None:
        if not name:
            return
        try:
            resp = requests.post(
                UPLOADTHING_DELETE_URL,
                headers={**self._headers(), "Content-Type": "application/json"},
                json={"fileKeys": [name], "keyType": "fileKey"},
                timeout=self.timeout,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.warning("Failed to delete UploadThing file %s: %s", name, exc)
            if raise_on_error:
                raise
