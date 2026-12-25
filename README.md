# vaultsens-sdk

Python SDK for VaultSens. API key + secret authentication with file upload, folder management, and image transform helpers.

## Install

```bash
pip install vaultsens-sdk
```

## Quick start

```python
from vaultsens_sdk import VaultSensClient

client = VaultSensClient(
    base_url="https://api.vaultsens.com",
    api_key="your-api-key",
    api_secret="your-api-secret",
)

result = client.upload_file("./photo.png", name="hero", compression="low")
print(result["data"]["_id"])   # file ID
print(result["data"]["url"])   # public URL
```

---

## API reference

### `VaultSensClient(base_url, api_key, api_secret, timeout=30)`

| Parameter | Type | Default | Description |
|---|---|---|---|
| `base_url` | `str` | — | Your VaultSens API base URL |
| `api_key` | `str` | — | API key |
| `api_secret` | `str` | — | API secret |
| `timeout` | `int` | `30` | Request timeout in seconds |

---

### Files

#### `upload_file(file_path, name=None, compression=None, folder_id=None, on_progress=None)`

Upload a single file.

```python
result = client.upload_file(
    "./photo.png",
    name="my-image",       # optional display name stored with the file
    compression="medium",  # compression level applied server-side
    folder_id="folder-id", # place the file inside this folder
)
```

**Upload parameters**

| Parameter | Type | Description |
|---|---|---|
| `file_path` | `str` | Path to the file on disk |
| `name` | `str?` | Display name stored with the file |
| `compression` | `str?` | Server-side compression: `'none'` \| `'low'` \| `'medium'` \| `'high'`. Must be allowed by your plan |
| `folder_id` | `str?` | ID of the folder to place the file in. Omit for root |

#### Large files

Files over 45 MB (`CHUNKED_UPLOAD_THRESHOLD`) are uploaded in parts automatically, so files up to your
plan's limit work (for example 200 MB on Business) without any change to your code. Pass `on_progress`
to follow the upload:

```python
client.upload_file(
    "./launch.mp4",
    on_progress=lambda uploaded, total: print(f"{uploaded * 100 // total}%"),
)
```

Each part is retried up to 3 times on network or server errors. If the upload fails, its parts are
deleted on the server. For custom flows the low-level calls are available: `start_upload(filename, size, mime_type=None, folder_id=None, compression=None)`,
`upload_part(upload_id, part_number, data)`, `get_upload(upload_id)` (shows `receivedParts`),
`complete_upload(upload_id)` and `abort_upload(upload_id)`.

Very large files are joined and stored in the background: the API answers `202` to the complete call, and
`complete_upload` (and `upload_file`/`upload_large_file`) wait for the file, checking every 3 seconds, so you
still get the file record back. Tune it with `complete_upload(upload_id, poll_interval=3.0, wait_timeout=21600)`.

#### `upload_files(file_paths, name=None, compression=None, folder_id=None)`

Upload multiple files in one request. Accepts the same parameters as `upload_file`.

```python
result = client.upload_files(
    ["./a.png", "./b.jpg"],
    compression="low",
    folder_id="folder-id",
)
```

#### `list_files(folder_id=None)`

List all files. Pass `folder_id` to filter by folder, or `"root"` for files not in any folder.

```python
all_files = client.list_files()
in_folder = client.list_files(folder_id="folder-id")
at_root   = client.list_files(folder_id="root")
```

#### `get_file_metadata(file_id)`

```python
meta = client.get_file_metadata("file-id")
```

#### `update_file(file_id, file_path, name=None, compression=None)`

Replace a file's content. Accepts `name` and `compression` — `folder_id` is not supported (file stays in its current folder).

```python
client.update_file("file-id", "./new-photo.png", compression="high")
```

#### `delete_file(file_id)`

```python
client.delete_file("file-id")
```

#### `build_file_url(file_id, **options)`

Build a URL for dynamic image transforms. No network request is made.

```python
url = client.build_file_url("file-id", width=800, height=600, format="webp", quality=80)
```

**Transform options**

| Option | Type | Description |
|---|---|---|
| `width` | `int?` | Output width in pixels |
| `height` | `int?` | Output height in pixels (fit: inside, aspect ratio preserved) |
| `format` | `str?` | Output format e.g. `'webp'`, `'jpeg'`, `'png'` |
| `quality` | `int?` | Compression quality `1–100` |

---

### Folders

#### `list_folders()`

```python
result = client.list_folders()
folders = result["data"]
```

#### `create_folder(name, parent_id=None)`

```python
result = client.create_folder("Marketing")
folder_id = result["data"]["_id"]

# nested folder
client.create_folder("2024", parent_id=folder_id)
```

#### `rename_folder(folder_id, name)`

```python
client.rename_folder("folder-id", "New Name")
```

#### `delete_folder(folder_id)`

Deletes the folder and moves all its files back to root.

```python
client.delete_folder("folder-id")
```

---

### Metrics

```python
result = client.get_metrics()
data = result["data"]
# data["totalFiles"], data["totalStorageBytes"], data["storageUsedPercent"], ...
```

---

## Error handling

All API errors raise a `VaultSensError` with a `code`, `status`, and `message`.

```python
from vaultsens_sdk import VaultSensClient, VaultSensError

try:
    client.upload_file("./photo.png")
except VaultSensError as e:
    print(e.status)   # HTTP status code
    print(e.code)     # machine-readable error code
    print(e.message)  # human-readable message

    if e.code == "FILE_TOO_LARGE":
        print("File exceeds your plan limit")
    elif e.code == "STORAGE_LIMIT":
        print("Storage quota exceeded")
    elif e.code == "MIME_TYPE_NOT_ALLOWED":
        print("File type not allowed on your plan")
    elif e.code == "FOLDER_COUNT_LIMIT":
        print("Folder count limit reached")
    elif e.code == "SUBSCRIPTION_INACTIVE":
        print("Subscription is not active")
```

### Error codes

| Code | Status | Description |
|---|---|---|
| `FILE_TOO_LARGE` | 413 | File exceeds plan's `maxFileSizeBytes` |
| `STORAGE_LIMIT` | 413 | Total storage quota exceeded |
| `FILE_COUNT_LIMIT` | 403 | Plan's `maxFilesCount` reached |
| `MIME_TYPE_NOT_ALLOWED` | 415 | File type blocked by plan |
| `COMPRESSION_NOT_ALLOWED` | 403 | Compression level not permitted by plan |
| `SUBSCRIPTION_INACTIVE` | 402 | User subscription is not active |
| `FOLDER_COUNT_LIMIT` | 403 | Plan's `maxFoldersCount` reached |
| `EMAIL_ALREADY_REGISTERED` | 400 | Duplicate email on register |
| `EMAIL_NOT_VERIFIED` | 403 | Login attempted before verifying email |
| `INVALID_CREDENTIALS` | 400 | Wrong email or password |
| `INVALID_OTP` | 400 | Bad or expired verification code |
| `UNAUTHORIZED` | 401 | Missing or invalid credentials |
| `NOT_FOUND` | 404 | Resource not found |
| `UNKNOWN` | — | Any other error |

---

## License

MIT
# Private media

Uploads are public by default. Pass `visibility="private"` to `upload_file`, `upload_files`, or `start_upload` to make them private from creation. Use `set_file_visibility(file_id, "private")` for an existing file, then `create_playback_grant(file_id, 900)` on a trusted server for a temporary browser URL. For HLS, upload every asset privately, call `create_media_package(entrypoint, files)`, then `create_media_package_playback_grant(package_id, 900)`. `set_media_package_visibility` and `delete_media_package` manage the package lifecycle. Keep API credentials on the server.

For `.m4s` segments, pass `mime_type="video/mp4"` to `upload_file` or `upload_large_file`.
