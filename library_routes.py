"""Folder library: put a folder of pictures on the Frame.

Each sub-folder of the library folder is a collection. Docent only reads the
folder; it never changes the files in it. ``build_router`` receives the server
module, which supplies TV access, data files and shared helpers at call time.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from PIL import Image
from samsungtvws.exceptions import ConnectionFailure, ResponseError

import folder_dialog
import library

log = logging.getLogger("docent")

_MY_PHOTOS = "MY-C0002"
INTERVALS = (3, 15, 60, 720, 1440)  # minutes the TV's slideshow accepts

srv = None  # the server module, set by build_router()
job: dict = {"state": "idle"}
task: asyncio.Task | None = None
# Held while library state is read and rewritten.
state_lock = asyncio.Lock()


def _load_state() -> dict:
    state = srv._safe_load_json(srv.LIBRARY_STATE_FILE, dict)
    for key in ("files", "uploads", "meta"):
        state.setdefault(key, {})
    return state


def _save_state(state: dict) -> None:
    srv._atomic_write_json(srv.LIBRARY_STATE_FILE, state)


def _root() -> Path | None:
    """The folder chosen in the app, else ``DOCENT_LIBRARY_DIR``."""
    saved = _load_state().get("root")
    return Path(saved) if saved else srv.LIBRARY_DIR


def _available(root: Path | None) -> bool:
    try:
        return root is not None and root.is_dir()
    except OSError:
        return False


def _scan() -> dict[str, list[Path]]:
    root = _root()
    if root is None:
        raise HTTPException(400, "No library folder has been chosen")
    try:
        if _available(root):
            return library.scan(root)
    except OSError as e:
        log.warning("Cannot read library folder %s: %s", root, e)
    raise HTTPException(503, f"Library folder is not reachable: {root}")


def _rel(collection: str, path: Path) -> str:
    return f"{collection}/{path.name}" if collection else path.name


def _collection_paths(body: dict) -> list[str]:
    """Relative paths of the pictures in ``{"collection": name}``."""
    collections = _scan()
    name = body.get("collection")
    if not isinstance(name, str) or name not in collections:
        raise HTTPException(404, "No such collection folder")
    if not collections[name]:
        raise HTTPException(400, "That folder has no pictures")
    return [_rel(name, p) for p in collections[name]]


def _index_library(state: dict) -> tuple[dict, dict]:
    """Fingerprint every library file.  Blocking: run in a worker thread.

    Returns ``({relative path: key}, {key: file info})``.  Results are cached
    in *state* by size and modification time.
    """
    keys, files, cache = {}, {}, {}
    for name, paths in _scan().items():
        for path in paths:
            rel = _rel(name, path)
            try:
                stat = path.stat()
                stamp = [stat.st_size, stat.st_mtime_ns]
                entry = state["files"].get(rel)
                if not entry or entry["stamp"] != stamp:
                    entry = {
                        "stamp": stamp,
                        "key": hashlib.sha256(path.read_bytes()).hexdigest(),
                        "sig": base64.b64encode(library.signature(library.render(path))).decode(),
                    }
            except Exception as e:
                raise ValueError(f"Cannot read {rel}: {e}") from e
            cache[rel] = entry
            keys[rel] = entry["key"]
            files.setdefault(entry["key"], {
                "path": path, "rel": rel, "sig": base64.b64decode(entry["sig"]),
            })
    state["files"] = cache
    return keys, files


def _my_photos(art) -> dict[str, dict]:
    return {i["content_id"]: i for i in art.available() if i.get("category_id") == _MY_PHOTOS}


def _thumbnails_for(art, content_ids: list[str]) -> dict[str, bytes]:
    if not srv._thumb_list_unsupported:
        try:
            result = art.get_thumbnail_list(content_ids)
        except ConnectionFailure as e:
            if "socket closed" not in str(e):
                raise
            return {}
        except ResponseError:
            pass  # older Frames reject the list request; fetch one at a time
        else:
            return {name.rsplit(".", 1)[0]: bytes(data) for name, data in result.items()}
    found = {}
    for cid in content_ids:
        data = srv._fetch_thumbnail(art, cid)
        if data:
            found[cid] = bytes(data)
    return found


async def _plan(paths: list[str]) -> tuple[dict, dict, dict, dict]:
    """Match the TV's pictures to library files and plan the swap.

    Changes nothing on the TV. Returns ``(plan, file info by key, links by
    content ID, keys by path)``.
    """
    async with state_lock:
        state = _load_state()
        keys, files = await asyncio.to_thread(_index_library, state)
        on_tv = await srv._tv_op(_my_photos)

        links, unrecorded = {}, []
        for cid, item in on_tv.items():
            # The date guards against the TV reusing an ID for another picture.
            record = state["uploads"].get(cid)
            if record and record["image_date"] == item.get("image_date") and record["key"] in files:
                links[cid] = record["key"]
            else:
                unrecorded.append(cid)

        if unrecorded:
            # Older Frames fetch one at a time, so allow more time for big sets.
            thumbs = await srv._tv_op(
                lambda art: _thumbnails_for(art, unrecorded),
                timeout=max(90, 3 * len(unrecorded)),
            )
            links.update(await asyncio.to_thread(
                library.match,
                {c: library.signature(data) for c, data in thumbs.items() if c in on_tv},
                {key: info["sig"] for key, info in files.items()},
            ))

        state["uploads"] = {
            c: {"key": key, "image_date": on_tv[c].get("image_date")} for c, key in links.items()
        }
        _save_state(state)
    plan = library.make_plan([keys[rel] for rel in paths], links, list(on_tv))
    return plan, files, links, keys


async def _show(content_id: str) -> None:
    try:
        await srv._tv_op(lambda art: art.select_image(content_id, show=True))
    except ResponseError:
        raise
    except Exception:
        # Some Frames switch without ever answering.
        current = await srv._tv_op(lambda art: art.get_current())
        if not isinstance(current, dict) or current.get("content_id") != content_id:
            raise


async def _run(paths: list[str], collection: str, *, interval: int, shuffle: bool,
               matte: str, delete_unknown: frozenset) -> None:
    """Put one folder on the Frame and start the slideshow.

    Uploads everything before deleting anything, so a failure leaves the old
    pictures in place, and running it again carries on where it stopped.
    """
    try:
        plan, files, _, keys = await _plan(paths)
        target = list(dict.fromkeys(keys[rel] for rel in paths))
        shown = {key: cid for cid, key in plan["keep"].items()}

        job.update(step="Uploading", done=0, total=len(plan["upload"]))
        for key in plan["upload"]:
            info = files[key]
            data = await asyncio.to_thread(library.render, info["path"])
            cid = await srv._tv_op(
                lambda art, _d=data: art.upload(_d, matte=matte, file_type="jpg"),
                attempts=1, timeout=120, fresh=True,
            )
            shown[key] = cid
            await _record_upload(cid, key, info["path"], data)
            job["done"] += 1

        job.update(step="Removing other pictures", done=0, total=0)
        remove = plan["delete"] + [c for c in plan["unknown"] if c in delete_unknown]
        # Show one of the new pictures first, so none being removed is on screen.
        await _show(shown[target[0]])
        if remove:
            await _remove_from_tv(remove)

        job.update(step="Starting the slideshow")

        def _start(art):
            art.set_slideshow_status(duration=interval, type=shuffle, category_id=_MY_PHOTOS)
            return art.get_slideshow_status()

        status = await srv._tv_op(_start)
        if str(status.get("value")) != str(interval):
            raise RuntimeError("The TV did not start the slideshow")
        kept = len([c for c in plan["unknown"] if c not in delete_unknown])
        note = f" {kept} picture(s) that are not in your folder were left on the Frame." if kept else ""
        message = f"{collection or 'Your pictures'} is now on the Frame.{note}"
        job.update(state="done", step="", message=message)
        log.info("Library swap finished: %s", message)
    except Exception as e:
        log.warning("Library swap failed during %s: %s", job.get("step"), e)
        job.update(state="error", message=f"{job.get('step')} failed: {str(e) or type(e).__name__}")
    finally:
        srv._invalidate_art_cache()


async def _record_upload(content_id: str, key: str, path: Path, data: bytes) -> None:
    item = (await srv._tv_op(_my_photos)).get(content_id, {})
    state = _load_state()
    state["uploads"][content_id] = {"key": key, "image_date": item.get("image_date")}
    _save_state(state)
    # Drop any cached thumbnail left over from an earlier use of this ID.
    (srv.THUMB_DIR / f"{content_id}.jpg").unlink(missing_ok=True)
    width, height = Image.open(io.BytesIO(data)).size
    # Docent's larger previews are served from here.
    preview = Image.open(io.BytesIO(data))
    preview.thumbnail((1280, 720), Image.LANCZOS)
    preview.convert("RGB").save(srv.ORIGINALS_DIR / f"{content_id}.jpg", "JPEG", quality=80)
    async with srv._meta_lock:
        meta = srv._load_artwork_meta()
        meta["artwork"][content_id] = state["meta"].get(key) or {
            "title": path.stem,
            "original_filename": path.name,
            "width": width,
            "height": height,
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
        }
        srv._save_artwork_meta(meta)


async def _remove_from_tv(content_ids: list[str]) -> None:
    # Keep titles and analysis so they return if the picture is uploaded again.
    state = _load_state()
    async with srv._meta_lock:
        meta = srv._load_artwork_meta()
        for cid in content_ids:
            record = meta["artwork"].get(cid)
            if record and cid in state["uploads"]:
                state["meta"][state["uploads"][cid]["key"]] = record
    _save_state(state)

    def _delete(art):
        art.delete_list(content_ids)
        return set(_my_photos(art)) & set(content_ids)

    left = await srv._tv_op(_delete, timeout=90)
    if left:
        raise RuntimeError(f"The TV kept {len(left)} image(s) that should have been removed")

    state = _load_state()
    async with srv._meta_lock:
        meta = srv._load_artwork_meta()
        for cid in content_ids:
            meta["artwork"].pop(cid, None)
            state["uploads"].pop(cid, None)
            (srv.THUMB_DIR / f"{cid}.jpg").unlink(missing_ok=True)
            (srv.ORIGINALS_DIR / f"{cid}.jpg").unlink(missing_ok=True)
        srv._save_artwork_meta(meta)
    _save_state(state)


# --- Routes ---

def _summary() -> dict:
    root = _root()
    result = {
        "configured": root is not None,
        "available": False,
        "root": str(root or ""),
        "intervals": list(INTERVALS),
        "collections": [],
    }
    if _available(root):
        try:
            found = library.scan(root)
        except OSError as e:
            log.warning("Cannot read library folder %s: %s", root, e)
            return result
        result["available"] = True
        result["collections"] = [{"name": n, "count": len(p)} for n, p in found.items() if p]
    return result


def _browse_roots() -> list[Path]:
    return folder_dialog.browse_roots(srv.LIBRARY_DIR)


def _browsable(path: str) -> Path:
    resolved = Path(path).resolve()
    roots = _browse_roots()
    if not any(resolved.is_relative_to(base.resolve()) for base in roots):
        places = ", ".join(str(base) for base in roots)
        raise HTTPException(403, f"Choose a folder inside one of: {places}")
    if not resolved.is_dir():
        raise HTTPException(404, "No such folder")
    return resolved


def _can_pick(request: Request) -> bool:
    """The dialog opens on Docent's computer, so only offer it to a browser there."""
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "::ffff:127.0.0.1") and folder_dialog.available()


def _save_root(folder: Path) -> None:
    state = _load_state()
    state["root"] = str(folder)
    _save_state(state)


def _check_idle() -> None:
    if job["state"] == "running":
        raise HTTPException(409, "Another library job is already running")


def build_router(server_module) -> APIRouter:
    global srv
    srv = server_module
    router = APIRouter(prefix="/api/library")
    chooser_lock = asyncio.Lock()

    @router.get("")
    async def get_library(request: Request):
        return {**await asyncio.to_thread(_summary), "native_picker": _can_pick(request)}

    @router.post("/pick")
    async def pick_folder(body: dict, request: Request):
        # Requiring a JSON body stops other websites from opening the dialog.
        if not _can_pick(request):
            raise HTTPException(403, "The folder dialog is only available on Docent's own computer")
        _check_idle()
        if chooser_lock.locked():
            raise HTTPException(409, "The folder dialog is already open")
        async with chooser_lock:
            current = _root()
            try:
                chosen = await folder_dialog.pick(str(current) if _available(current) else None)
            except folder_dialog.DialogError as e:
                log.warning("Folder dialog failed: %s", e)
                raise HTTPException(500, "Could not open the folder dialog")
        cancelled = chosen is None
        if not cancelled:
            folder = Path(chosen)
            if not folder.is_absolute() or not folder.is_dir():
                raise HTTPException(400, "That is not a folder Docent can read")
            _check_idle()
            _save_root(folder)
        return {**await asyncio.to_thread(_summary), "native_picker": True, "cancelled": cancelled}

    @router.put("/settings")
    async def save_settings(body: dict):
        _check_idle()
        folder = _browsable(str(body.get("root") or ""))
        _save_root(folder)
        return await asyncio.to_thread(_summary)

    @router.get("/browse")
    async def browse(path: str = ""):
        folder = _browsable(path or str(_browse_roots()[0]))
        try:
            folders = sorted(
                (p.name for p in folder.iterdir()
                 if not p.name.startswith((".", "@", "#")) and p.is_dir()),
                key=str.lower,
            )
        except OSError as e:
            raise HTTPException(403, f"Cannot open that folder: {e.strerror}")
        parent = folder.parent
        # The top of a drive is its own parent.
        allowed = parent != folder and any(
            parent.is_relative_to(base.resolve()) for base in _browse_roots())
        return {"path": str(folder), "parent": str(parent) if allowed else None,
                "folders": folders, "places": [str(base) for base in _browse_roots()]}

    @router.post("/plan")
    async def plan_changes(body: dict):
        _check_idle()
        paths = _collection_paths(body)
        try:
            plan, files, _, _ = await _plan(paths)
        except ValueError as e:
            raise HTTPException(400, str(e))
        except Exception as e:
            log.warning("Library plan failed: %s", e)
            raise HTTPException(502, "Cannot reach TV — is it on, connected, and in Art Mode?")
        return {
            "keep": len(plan["keep"]),
            "upload": len(plan["upload"]),
            "delete": len(plan["delete"]),
            "unknown": plan["unknown"],
        }

    @router.get("/status")
    async def status():
        return job

    @router.post("/show")
    async def show(body: dict):
        global job, task
        interval = body.get("interval", 15)
        if type(interval) is not int or interval not in INTERVALS:
            raise HTTPException(400, f"interval must be one of {list(INTERVALS)}")
        delete_unknown = body.get("delete_unknown") or []
        srv._validate_content_ids(delete_unknown)
        matte = body.get("matte") or "none"
        srv._validate_matte_id(matte)
        paths = _collection_paths(body)
        _check_idle()
        job = {"state": "running", "step": "Checking the TV", "done": 0, "total": 0, "message": ""}
        task = asyncio.create_task(_run(
            paths, body["collection"], interval=interval,
            shuffle=bool(body.get("shuffle", True)), matte=matte,
            delete_unknown=frozenset(delete_unknown),
        ))
        return job

    return router
