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

#### `upload_file(file_path, name=None, compression=None, folder_id=None)`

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

### Imports (migrate from S3 or Cloudinary)

Copy existing files into VaultSens from any S3-compatible bucket (AWS S3, Cloudflare R2, Backblaze B2,
Supabase Storage, MinIO) or from Cloudinary. VaultSens copies the files in the background.

- The source credentials are tested before the import starts, so a wrong key or bucket fails immediately.
- Files go through the same type checks and plan limits as uploads. Originals are kept (`compression: none`).
- The folder structure is recreated. Re-running an import skips files that were already imported and are unchanged.
- Credentials are encrypted at rest and deleted when the import finishes, fails or is cancelled.
- If a plan limit is reached the import is `paused` (see `reason`); resume it after upgrading.
- Use a read-only key for the source. Only one import per workspace can be active (`CONFLICT` otherwise).
- Requires the `imports.manage` workspace permission (API keys have it).

```python
import os

job = client.create_import(
    {"type": "s3", "bucket": "my-uploads", "region": "eu-west-1", "prefix": "images/"},
    {"accessKeyId": os.environ["AWS_ACCESS_KEY_ID"], "secretAccessKey": os.environ["AWS_SECRET_ACCESS_KEY"]},
)["data"]

done = client.wait_for_import(
    job["id"],
    on_progress=lambda j: print(f"{j['counters']['imported']}/{j['counters']['discovered']} imported"),
)
if done["status"] == "paused":
    print(done["reason"])          # e.g. {"code": "STORAGE_LIMIT", ...}; upgrade, then client.resume_import(job["id"])

failed = client.list_import_items(job["id"], status="failed")["data"]["items"]

# Old URL -> new URL, to update the URLs stored in your database
for row in client.get_import_mapping(job["id"])["data"]:
    for old_url in row["oldUrls"]:
        db.execute("UPDATE products SET image_url = %s WHERE image_url = %s", (row["newUrl"], old_url))

# Cloudinary
client.create_import({"type": "cloudinary", "cloudName": "my-cloud"}, {"apiKey": "...", "apiSecret": "..."})
```

Other sources use `endpoint`:
Cloudflare R2 `https://<account-id>.r2.cloudflarestorage.com` (region `auto`),
Backblaze B2 `https://s3.<region>.backblazeb2.com`,
Supabase Storage `https://<project-ref>.supabase.co/storage/v1/s3`.
If your app served the files from a CDN or custom domain, add `publicBaseUrl` so those URLs are in the mapping too.

Methods: `create_import`, `get_import`, `list_imports`, `wait_for_import(id, interval=2.0, timeout=None, on_progress=None)`,
`cancel_import`, `resume_import`, `list_import_items(id, status=None, page=None, limit=None)`,
`get_import_mapping`, `get_import_mapping_csv`.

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
| `CONFLICT` | 409 | E.g. another import is already in progress |
| `UNKNOWN` | — | Any other error |

---

## License

MIT
