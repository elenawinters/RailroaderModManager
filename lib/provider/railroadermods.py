"""
RailroaderMods.com provider for RailroaderModManager (RMM).

RMM-ID format (uses existing lib/rmmlib.py regex):
    railroader-rrm%slug+ela-meat-packing
    railroader-rrm%jamesplotts+ela-meat-packing
    railroader-rrm@0.3.3%slug+ela-meat-packing
    railroader-rrm%slug+ela-meat-packing#387

No API key is required; downloads stream directly into RMM's CACHE_PATH
with SHA-256 verification.
"""
from collections import OrderedDict
from pathlib import Path
import asyncio
import copy
import hashlib
import json
import logging
import re
import sys

import aiofiles
import httpx

from lib import system, web
from lib.data import data
from lib.rmmlib import DELIMITER, parse_id_string
from lib.system import does_zipfile_exist
from utils import setup_logging

log = logging.getLogger(__name__)
setup_logging(log)

BASE_URL = "https://railroadermods.com"
HEADERS = {
    "Accept": "application/json",
    "User-Agent": "RailroaderModManager/RMM (+https://github.com/elenawinters/RailroaderModManager)",
}

VCACHE = {}
_DOWNLOAD_LOCKS: dict[str, asyncio.Lock] = {}


def _mod_ref(meta) -> str:
    if meta.author and meta.repo:
        return f"{meta.author}+{meta.repo}"
    if meta.repo:
        return meta.repo
    if meta.author:
        return meta.author
    return ""


class API:
    @staticmethod
    async def get_mod_data(mod_ref: str):
        url = f"{BASE_URL}/api/v1/rmm/mods/{mod_ref}.json"
        response = await web.Client(url, timeout=60, headers=HEADERS).async_get()
        if response and response.status_code == 200:
            return response.json()
        log.error(
            f"Failed to fetch RailroaderMods metadata for {mod_ref}: "
            f"{response.status_code if response else 'No Response'}"
        )
        return {}

    @staticmethod
    async def get_mod_files(mod_ref: str):
        url = f"{BASE_URL}/api/v1/rmm/mods/{mod_ref}/files.json"
        response = await web.Client(url, timeout=60, headers=HEADERS).async_get()
        if response and response.status_code == 200:
            return response.json()
        log.error(
            f"Failed to fetch RailroaderMods files for {mod_ref}: "
            f"{response.status_code if response else 'No Response'}"
        )
        return {}


def _format_files(moddata):
    entries = moddata.get("files", []) if isinstance(moddata, dict) else []
    versions = {}
    for f in entries:
        key = DELIMITER.join([str(f["version"]), str(f["file_id"]), str(f["name"])])
        versions[key] = f
    return OrderedDict(reversed(list(versions.items())))


def _version_tuple(v: str):
    nums = re.findall(r"\d+", v or "")
    return tuple(int(x) for x in nums) if nums else (0,)


def _select_files(versions, meta):
    if meta.fileid:
        for key, item in versions.items():
            if key.split(DELIMITER)[1] == str(meta.fileid):
                return [item]
        return []

    filtered = versions
    if meta.search:
        filtered = {
            k: v
            for k, v in filtered.items()
            if all(s.lower() in k.lower() for s in meta.search)
        }
    if meta.exclude:
        filtered = {
            k: v
            for k, v in filtered.items()
            if not any(e.lower() in k.lower() for e in meta.exclude)
        }
    if not filtered:
        return []

    if meta.version:
        target = meta.version.lstrip("vV")
        if meta.version == "latest":
            paired = [
                (k.split(DELIMITER)[0], _version_tuple(k.split(DELIMITER)[0]))
                for k in filtered.keys()
            ]
            target = max(paired, key=lambda pair: pair[1])[0]
        return [
            v
            for k, v in filtered.items()
            if k.split(DELIMITER)[0].lstrip("vV") == target
        ]

    # Default: single newest release
    first_key = next(iter(filtered))
    return [filtered[first_key]]


async def _download_to_cache(
    download_url: str, dest: Path, expected_sha256: str = ""
) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    try:
        async with httpx.AsyncClient(
            follow_redirects=True, timeout=300, headers=HEADERS
        ) as client:
            async with client.stream("GET", download_url) as resp:
                if resp.status_code != 200:
                    log.error(f"Download failed ({resp.status_code}) for {download_url}")
                    return False
                async with aiofiles.open(tmp, "wb") as f:
                    async for chunk in resp.aiter_bytes(65536):
                        h.update(chunk)
                        await f.write(chunk)
        if expected_sha256 and h.hexdigest().lower() != expected_sha256.lower():
            log.error(
                f"SHA-256 mismatch for {dest.name}: "
                f"expected {expected_sha256}, got {h.hexdigest()}"
            )
            tmp.unlink(missing_ok=True)
            return False
        tmp.replace(dest)
        return True
    except Exception as exc:
        log.exception(f"Error downloading {download_url}: {exc}")
        tmp.unlink(missing_ok=True)
        return False


async def init(id_string: str):
    meta = parse_id_string(id_string)
    mod_ref = _mod_ref(meta)
    if not mod_ref:
        log.error(
            f"Invalid RailroaderMods RMM-ID "
            f"(expected railroader-rrm%slug+<slug>): {id_string}"
        )
        return

    if mod_ref not in VCACHE:
        raw = await API.get_mod_files(mod_ref)
        if not raw:
            return
        VCACHE[mod_ref] = {
            "name": raw.get("name", mod_ref),
            "files": _format_files(raw),
        }

    cached = VCACHE[mod_ref]
    selected = copy.deepcopy(_select_files(cached["files"], meta))
    if not selected:
        log.error(f"No matching files found on RailroaderMods.com for {id_string}")
        return

    moddat = data.base["mods"].find_one(modid=id_string)
    current_version = moddat["version"] if moddat else None

    pending_files = []
    pending_fileids = []
    last_version = None

    for f in selected:
        if f["version"] == current_version and "--force" not in sys.argv:
            log.debug(
                f"No update available for {id_string} "
                f"(current version: {current_version})"
            )
            return

        cache_name = f"rrm_{f['file_id']}_{f['file_name']}"
        cache_path = Path(system.CACHE_PATH, cache_name)
        dl_path = Path(system.DOWNLOADS_PATH, cache_name)

        lock = _DOWNLOAD_LOCKS.setdefault(cache_name, asyncio.Lock())
        async with lock:
            if not await does_zipfile_exist(cache_path, False, False) and not await does_zipfile_exist(
                dl_path, False, False
            ):
                log.info(
                    f"Downloading {cached['name']} {f['version']} "
                    f"directly from RailroaderMods.com..."
                )
                ok = await _download_to_cache(
                    f["download_url"], cache_path, f.get("sha256", "")
                )
                if not ok:
                    return

        pending_files.append(cache_name)
        pending_fileids.append(f["file_id"])
        last_version = f["version"]

    data.base["mods"].upsert(
        {
            "modid": id_string,
            "name": cached["name"],
            "pending_filenames": json.dumps(pending_files),
            "pending_fileids": json.dumps(pending_fileids),
            "pending_version": last_version,
        },
        ["modid"],
    )
