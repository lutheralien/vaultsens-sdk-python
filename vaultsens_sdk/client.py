from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Callable, Dict, Optional

import requests


def _resolve_error_code(status: int, message: str) -> str:
    m = message.lower()
    if status == 413 and "storage limit" in m:
        return "STORAGE_LIMIT"
    if status == 413:
        return "FILE_TOO_LARGE"
    if status == 415:
        return "MIME_TYPE_NOT_ALLOWED"
    if status == 402:
        return "SUBSCRIPTION_INACTIVE"
    if status == 403 and "compression" in m:
        return "COMPRESSION_NOT_ALLOWED"
    if status == 403 and "folder" in m:
        return "FOLDER_COUNT_LIMIT"
    if status == 403 and ("file" in m or "maximum" in m):
        return "FILE_COUNT_LIMIT"
    if status == 403 and "email" in m:
        return "EMAIL_NOT_VERIFIED"
    if status == 400 and "already registered" in m:
        return "EMAIL_ALREADY_REGISTERED"
    if status == 400 and ("invalid email or password" in m or "invalid credentials" in m):
        return "INVALID_CREDENTIALS"
    if status == 400 and "otp" in m:
        return "INVALID_OTP"
    if status == 401:
        return "UNAUTHORIZED"
    if status == 404:
        return "NOT_FOUND"
    if status == 409:
        return "CONFLICT"
    return "UNKNOWN"


@dataclass
class VaultSensError(Exception):
    """
    Raised when the VaultSens API returns an error response.

    Attributes:
        message:    Human-readable error description from the API.
        status:     HTTP status code.
        code:       Machine-readable error code (e.g. ``"FILE_TOO_LARGE"``).
        data:       Raw response payload, if any.

    Error codes:
        FILE_TOO_LARGE           – 413: file exceeds plan's maxFileSizeBytes
        STORAGE_LIMIT            – 413: total storage quota exceeded
        FILE_COUNT_LIMIT         – 403: plan's maxFilesCount reached
        MIME_TYPE_NOT_ALLOWED    – 415: file type blocked by plan
        COMPRESSION_NOT_ALLOWED  – 403: compression level not permitted by plan
        SUBSCRIPTION_INACTIVE    – 402: user subscription is not active
        FOLDER_COUNT_LIMIT       – 403: plan's maxFoldersCount reached
        EMAIL_ALREADY_REGISTERED – 400: duplicate email on register
        EMAIL_NOT_VERIFIED       – 403: login before verifying email
        INVALID_CREDENTIALS      – 400: wrong email or password
        INVALID_OTP              – 400: bad/expired verification code
        UNAUTHORIZED             – 401
        NOT_FOUND                – 404
        CONFLICT                 – 409: e.g. another import is already in progress
        UNKNOWN                  – anything else
    """

    message: str
    status: int
    data: Optional[Any] = None
    code: str = field(init=False)

    def __post_init__(self) -> None:
        self.code = _resolve_error_code(self.status, self.message)

    def __str__(self) -> str:
        return f"{self.status} [{self.code}]: {self.message}"


class VaultSensClient:
    def __init__(
        self,
        base_url: str,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
        timeout: int = 30,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.api_secret = api_secret
        self.timeout = timeout

    def set_auth(self, api_key: str, api_secret: str) -> None:
        self.api_key = api_key
        self.api_secret = api_secret

    def _headers(self) -> Dict[str, str]:
        if not self.api_key or not self.api_secret:
            raise VaultSensError("API key and secret are required", 401)
        return {
            "x-api-key": self.api_key,
            "x-api-secret": self.api_secret,
        }

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{self.base_url}{path}"
        response = requests.request(method, url, headers=self._headers(), timeout=self.timeout, **kwargs)
        try:
            payload = response.json()
        except ValueError:
            payload = response.text

        if not response.ok:
            message = payload.get("message") if isinstance(payload, dict) else response.reason
            raise VaultSensError(message or response.reason, response.status_code, payload)

        return payload

    def upload_file(self, file_path: str, name: Optional[str] = None, compression: Optional[str] = None, folder_id: Optional[str] = None) -> Any:
        files = {"file": open(file_path, "rb")}
        data: Dict[str, Any] = {}
        if name:
            data["name"] = name
        if compression is not None:
            data["compression"] = compression
        if folder_id is not None:
            data["folderId"] = folder_id
        try:
            return self._request("POST", "/api/v1/files/upload", files=files, data=data)
        finally:
            files["file"].close()

    def upload_files(self, file_paths: list[str], name: Optional[str] = None, compression: Optional[str] = None, folder_id: Optional[str] = None) -> Any:
        files = [("files", open(path, "rb")) for path in file_paths]
        data: Dict[str, Any] = {}
        if name:
            data["name"] = name
        if compression is not None:
            data["compression"] = compression
        if folder_id is not None:
            data["folderId"] = folder_id
        try:
            return self._request("POST", "/api/v1/files/upload", files=files, data=data)
        finally:
            for _, fh in files:
                fh.close()

    def list_files(self, folder_id: Optional[str] = None) -> Any:
        path = f"/api/v1/files?folderId={folder_id}" if folder_id else "/api/v1/files"
        return self._request("GET", path)

    def list_folders(self) -> Any:
        return self._request("GET", "/api/v1/folders")

    def create_folder(self, name: str, parent_id: Optional[str] = None) -> Any:
        data: Dict[str, Any] = {"name": name}
        if parent_id is not None:
            data["parentId"] = parent_id
        return self._request("POST", "/api/v1/folders", json=data)

    def rename_folder(self, folder_id: str, name: str) -> Any:
        return self._request("PATCH", f"/api/v1/folders/{folder_id}", json={"name": name})

    def delete_folder(self, folder_id: str) -> Any:
        return self._request("DELETE", f"/api/v1/folders/{folder_id}")

    def get_file_metadata(self, file_id: str) -> Any:
        return self._request("GET", f"/api/v1/files/metadata/{file_id}")

    def update_file(
        self,
        file_id: str,
        file_path: str,
        name: Optional[str] = None,
        compression: Optional[str] = None,
    ) -> Any:
        files = {"file": open(file_path, "rb")}
        data: Dict[str, Any] = {}
        if name:
            data["name"] = name
        if compression is not None:
            data["compression"] = compression
        try:
            return self._request("PUT", f"/api/v1/files/{file_id}", files=files, data=data)
        finally:
            files["file"].close()

    def delete_file(self, file_id: str) -> Any:
        return self._request("DELETE", f"/api/v1/files/{file_id}")

    def get_metrics(self) -> Any:
        return self._request("GET", "/api/v1/metrics")

    # ---- Imports (migrate from S3-compatible storage or Cloudinary) ----

    def create_import(
        self,
        source: Dict[str, Any],
        credentials: Dict[str, str],
        options: Optional[Dict[str, Any]] = None,
    ) -> Any:
        """Start importing files into VaultSens. The API tests the credentials first.

        S3-compatible: ``source={"type": "s3", "bucket": "...", "region": "...", "endpoint": "...", "prefix": "..."}``
        with ``credentials={"accessKeyId": "...", "secretAccessKey": "..."}``.
        Cloudinary: ``source={"type": "cloudinary", "cloudName": "..."}`` with
        ``credentials={"apiKey": "...", "apiSecret": "..."}``.
        ``options``: ``compression`` (default ``"none"``), ``preserveFolders`` (default ``True``), ``targetFolderId``.
        Only one import per workspace can be active; otherwise a ``CONFLICT`` error is raised.
        """
        body: Dict[str, Any] = {"source": source, "credentials": credentials}
        if options:
            body["options"] = options
        return self._request("POST", "/api/v1/imports", json=body)

    def list_imports(self) -> Any:
        return self._request("GET", "/api/v1/imports")

    def get_import(self, import_id: str) -> Any:
        return self._request("GET", f"/api/v1/imports/{import_id}")

    def cancel_import(self, import_id: str) -> Any:
        """Cancel a queued, running or paused import. Its stored source credentials are deleted."""
        return self._request("POST", f"/api/v1/imports/{import_id}/cancel")

    def resume_import(self, import_id: str) -> Any:
        """Resume a paused import, e.g. after upgrading the plan whose limit paused it."""
        return self._request("POST", f"/api/v1/imports/{import_id}/resume")

    def list_import_items(
        self,
        import_id: str,
        status: Optional[str] = None,
        page: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> Any:
        """Per-file results. ``status`` is one of ``"pending"``, ``"imported"``, ``"failed"``."""
        params: Dict[str, Any] = {}
        if status:
            params["status"] = status
        if page:
            params["page"] = page
        if limit:
            params["limit"] = limit
        return self._request("GET", f"/api/v1/imports/{import_id}/items", params=params)

    def get_import_mapping(self, import_id: str) -> Any:
        """Old URL -> new URL for every imported file: ``[{"sourceId", "oldUrls", "newUrl", "fileId"}]``."""
        return self._request("GET", f"/api/v1/imports/{import_id}/mapping", params={"format": "json"})

    def get_import_mapping_csv(self, import_id: str) -> str:
        """The same mapping as CSV text (source_id,old_url,new_url,file_id), one row per old URL."""
        return self._request("GET", f"/api/v1/imports/{import_id}/mapping")

    def wait_for_import(
        self,
        import_id: str,
        interval: float = 2.0,
        timeout: Optional[float] = None,
        on_progress: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Poll until the import stops running (completed, failed, cancelled or paused) and return it."""
        started = time.monotonic()
        while True:
            job = self.get_import(import_id)["data"]
            if on_progress:
                on_progress(job)
            if job["status"] not in ("queued", "running"):
                return job
            if timeout is not None and time.monotonic() - started > timeout:
                raise VaultSensError(f"Import {import_id} is still {job['status']} after {timeout}s", 408)
            time.sleep(interval)

    def build_file_url(self, file_id: str, **options: Any) -> str:
        url = f"{self.base_url}/api/v1/files/{file_id}"
        if options:
            query = "&".join(f"{k}={v}" for k, v in options.items())
            return f"{url}?{query}"
        return url
