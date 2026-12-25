from __future__ import annotations

import mimetypes
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

import requests

# Files larger than this are uploaded in parts automatically (the single-request limit is 50 MB).
CHUNKED_UPLOAD_THRESHOLD = 45 * 1024 * 1024
# A 16 MB part needs longer than a normal request on a slow connection.
_PART_TIMEOUT = 120


def _file_part(file_path: str, mime_type: Optional[str] = None) -> tuple:
    """A multipart file entry with its type. Without one, the file is sent as text/plain and the API
    rejects any binary file (image, PDF, ...) as a type mismatch."""
    filename = os.path.basename(file_path)
    return (filename, open(file_path, "rb"), mime_type or mimetypes.guess_type(filename)[0] or "application/octet-stream")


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

    def _request(self, method: str, path: str, extra_headers: Optional[Dict[str, str]] = None, timeout: Optional[int] = None, **kwargs: Any) -> Any:
        url = f"{self.base_url}{path}"
        headers = {**self._headers(), **(extra_headers or {})}
        response = requests.request(method, url, headers=headers, timeout=timeout or self.timeout, **kwargs)
        try:
            payload = response.json()
        except ValueError:
            payload = response.text

        if not response.ok:
            message = payload.get("message") if isinstance(payload, dict) else response.reason
            raise VaultSensError(message or response.reason, response.status_code, payload)

        return payload

    def upload_file(
        self,
        file_path: str,
        name: Optional[str] = None,
        compression: Optional[str] = None,
        folder_id: Optional[str] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
        visibility: str = "public",
        mime_type: Optional[str] = None,
    ) -> Any:
        """Upload one file. Files over 45 MB are sent in parts automatically, so files up to your plan's
        limit work. ``on_progress(uploaded_bytes, total_bytes)`` is called as large files upload."""
        if os.path.getsize(file_path) > CHUNKED_UPLOAD_THRESHOLD:
            return self.upload_large_file(file_path, name=name, compression=compression, folder_id=folder_id, on_progress=on_progress, visibility=visibility, mime_type=mime_type)
        files = {"file": _file_part(file_path, mime_type)}
        data: Dict[str, Any] = {}
        if name:
            data["name"] = name
        if compression is not None:
            data["compression"] = compression
        if folder_id is not None:
            data["folderId"] = folder_id
        data["visibility"] = visibility
        try:
            return self._request("POST", "/api/v1/files/upload", files=files, data=data)
        finally:
            files["file"][1].close()

    def upload_large_file(
        self,
        file_path: str,
        name: Optional[str] = None,
        compression: Optional[str] = None,
        folder_id: Optional[str] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
        visibility: str = "public",
        mime_type: Optional[str] = None,
    ) -> Any:
        """Upload a file in parts (any size up to your plan's limit). Each part is retried up to 3 times on
        network or server errors. If the upload fails, its parts are deleted on the server."""
        size = os.path.getsize(file_path)
        filename = os.path.basename(file_path)
        ext = os.path.splitext(filename)[1]
        # Same rule as single uploads: a custom name without an extension keeps the original one.
        final_name = (name if os.path.splitext(name)[1] else f"{name}{ext}") if name else filename
        mime_type = mime_type or mimetypes.guess_type(filename)[0]
        session = self.start_upload(final_name, size, mime_type=mime_type, folder_id=folder_id, compression=compression, visibility=visibility)["data"]
        try:
            uploaded = 0
            with open(file_path, "rb") as fh:
                for n in range(1, session["totalParts"] + 1):
                    data = fh.read(session["partSize"])
                    for attempt in range(1, 4):
                        try:
                            self.upload_part(session["id"], n, data)
                            break
                        except (requests.RequestException, VaultSensError) as exc:
                            retryable = not isinstance(exc, VaultSensError) or exc.status >= 500 or exc.status == 429
                            if attempt == 3 or not retryable:
                                raise
                            time.sleep(attempt)
                    uploaded += len(data)
                    if on_progress:
                        on_progress(uploaded, size)
            return self.complete_upload(session["id"])
        except Exception:
            try:
                self.abort_upload(session["id"])
            except Exception:
                pass
            raise

    def start_upload(
        self,
        filename: str,
        size: int,
        mime_type: Optional[str] = None,
        folder_id: Optional[str] = None,
        compression: Optional[str] = None,
        visibility: str = "public",
    ) -> Any:
        """Low-level chunked upload: start a session. Most apps should use upload_file."""
        body: Dict[str, Any] = {"filename": filename, "size": size}
        if mime_type:
            body["mimeType"] = mime_type
        if folder_id:
            body["folderId"] = folder_id
        if compression is not None:
            body["compression"] = compression
        body["visibility"] = visibility
        return self._request("POST", "/api/v1/uploads", json=body)

    def upload_part(self, upload_id: str, part_number: int, data: bytes) -> Any:
        """Send part ``part_number`` (1-based). Every part is ``partSize`` bytes except the last."""
        return self._request(
            "PUT",
            f"/api/v1/uploads/{upload_id}/parts/{part_number}",
            data=data,
            extra_headers={"Content-Type": "application/octet-stream"},
            timeout=max(self.timeout, _PART_TIMEOUT),
        )

    def get_upload(self, upload_id: str) -> Any:
        """Status of a chunked upload, including ``receivedParts`` (to resume after an interruption)."""
        return self._request("GET", f"/api/v1/uploads/{upload_id}")

    def complete_upload(self, upload_id: str, poll_interval: float = 3.0, wait_timeout: float = 6 * 3600) -> Any:
        """Join the parts and store the file. Safe to retry; returns the same file record as upload_file.

        Large files are finished in the background: the API answers 202 and this method waits, checking
        the upload every ``poll_interval`` seconds (up to ``wait_timeout``), until the file is ready.
        """
        deadline = time.monotonic() + wait_timeout

        def call_complete() -> Any:
            # Returns the response with the file, or None while the server is still working on it.
            try:
                result = self._request("POST", f"/api/v1/uploads/{upload_id}/complete", timeout=max(self.timeout, _PART_TIMEOUT))
            except VaultSensError as error:
                # A proxy timeout: the server may still be finishing the file.
                if error.status in (408, 502, 503, 504, 524):
                    return None
                raise
            except requests.exceptions.RequestException:
                return None  # dropped connection or client timeout; check the upload instead
            data = result.get("data") if isinstance(result, dict) else None
            if isinstance(data, dict) and data.get("status") == "completing" and "totalParts" in data:
                return None  # 202
            return result

        resumes = 0
        done = call_complete()
        while done is None:
            if time.monotonic() > deadline:
                raise VaultSensError("Timed out waiting for the upload to finish", 408)
            time.sleep(poll_interval)
            try:
                session = self.get_upload(upload_id)["data"]
            except VaultSensError as error:
                if error.status >= 500 or error.status == 408:
                    continue
                raise
            except requests.exceptions.RequestException:
                continue
            status = session.get("status")
            err = session.get("error") or {}
            if status == "completed" and session.get("file"):
                return {"status": 200, "message": "File uploaded successfully", "data": session["file"]}
            if status == "completed":
                done = call_complete()  # older API: ask for the file again
            elif status in ("failed", "aborted"):
                raise VaultSensError(err.get("message") or f"Upload {status}", err.get("status") or 410, session)
            elif status == "open":
                # Completing was interrupted (e.g. a server restart) or parts are missing.
                if err.get("status") == 400 or resumes >= 5:
                    raise VaultSensError(err.get("message") or "The upload could not be completed", err.get("status") or 500, session)
                resumes += 1
                done = call_complete()  # resumes where it stopped
        return done

    def abort_upload(self, upload_id: str) -> Any:
        """Cancel a chunked upload and delete its parts."""
        return self._request("DELETE", f"/api/v1/uploads/{upload_id}")

    def upload_files(self, file_paths: list[str], name: Optional[str] = None, compression: Optional[str] = None, folder_id: Optional[str] = None, visibility: str = "public") -> Any:
        files = [("files", _file_part(path)) for path in file_paths]
        data: Dict[str, Any] = {}
        if name:
            data["name"] = name
        if compression is not None:
            data["compression"] = compression
        if folder_id is not None:
            data["folderId"] = folder_id
        data["visibility"] = visibility
        try:
            return self._request("POST", "/api/v1/files/upload", files=files, data=data)
        finally:
            for _, part in files:
                part[1].close()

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

    def set_file_visibility(self, file_id: str, visibility: str) -> Any:
        return self._request("PATCH", f"/api/v1/files/{file_id}/visibility", json={"visibility": visibility})

    def create_playback_grant(self, file_id: str, expires_in_seconds: int = 900) -> Any:
        return self._request("POST", f"/api/v1/files/{file_id}/playback-grants", json={"expiresInSeconds": expires_in_seconds})

    def create_media_package(self, entrypoint: str, files: list[dict[str, str]]) -> Any:
        return self._request("POST", "/api/v1/media/packages", json={"entrypoint": entrypoint, "files": files})

    def set_media_package_visibility(self, package_id: str, visibility: str) -> Any:
        return self._request("PATCH", f"/api/v1/media/packages/{package_id}/visibility", json={"visibility": visibility})

    def delete_media_package(self, package_id: str) -> Any:
        return self._request("DELETE", f"/api/v1/media/packages/{package_id}")

    def create_media_package_playback_grant(self, package_id: str, expires_in_seconds: int = 900) -> Any:
        return self._request("POST", f"/api/v1/media/packages/{package_id}/playback-grants", json={"expiresInSeconds": expires_in_seconds})

    def update_file(
        self,
        file_id: str,
        file_path: str,
        name: Optional[str] = None,
        compression: Optional[str] = None,
    ) -> Any:
        files = {"file": _file_part(file_path)}
        data: Dict[str, Any] = {}
        if name:
            data["name"] = name
        if compression is not None:
            data["compression"] = compression
        try:
            return self._request("PUT", f"/api/v1/files/{file_id}", files=files, data=data)
        finally:
            files["file"][1].close()

    def delete_file(self, file_id: str) -> Any:
        return self._request("DELETE", f"/api/v1/files/{file_id}")

    def get_metrics(self) -> Any:
        return self._request("GET", "/api/v1/metrics")

    def build_file_url(self, file_id: str, **options: Any) -> str:
        url = f"{self.base_url}/api/v1/files/{file_id}"
        if options:
            query = "&".join(f"{k}={v}" for k, v in options.items())
            return f"{url}?{query}"
        return url
