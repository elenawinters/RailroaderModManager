from lib.provider.nexus import search_nexus_file_data
from lib.rmmlib import DELIMITER, parse_id_string
from lib.system import does_zipfile_exist
from collections import OrderedDict
from utils import setup_logging
from lib.config import config
from datetime import datetime
from lib.data import data
from pathlib import Path
from sqids import Sqids
from lib import system
from lib import web
import fnmatch
import logging
import json
import copy
import sys
import re


log = logging.getLogger(__name__)
setup_logging(log)

# TODO: Check the SHA-256 hash of the downloaded file against API.
# This is not very high of a priority for me, as I mainly use Nexus Mods. Will likely see if I can implement something like this for Nexus/GitHub as well.

# I realized about half-way through making this that RailroaderMods has implemented RMM specific API endpoints.
# While I could use those, I'd rather take advantage of the more generic API.

class API:
    @staticmethod
    async def get_mod_files(repo):
        url = f"https://railroadermods.com/api/v1/mods/{repo}/versions"
        headers = {
            "accept": "application/json",
            "user-agent": "RailroaderModManager/RMM",
        }
        response = await web.Client(url, timeout=120, headers=headers).async_get()
        if response and response.status_code == 200:
            return response.json()
        else:
            log.error(f"Failed to fetch mod files for {repo}: {f'{response.status_code} - {response.text}' if response else 'No Response'}")
            return {}


def format_file_data(moddata, meta):
    if 'versions' in moddata:
        moddata = moddata['versions']
    else:
        log.warning(f"No 'versions' key in moddata for {meta.game}-{meta.mod}%{meta.author}/{meta.repo}. Using raw moddata.")
    versions = {}
    for version in moddata:
        versions[DELIMITER.join([str(version['version_number']), str(version['id']), str(version['loader'])])] = version
    return OrderedDict(list(versions.items()))


async def fetch_file_info(id_string):
    meta = parse_id_string(id_string)
    data = await API.get_mod_files(meta.repo)
    if not data: 
        log.error(f"No data returned for {id_string}")
        return None

    cache_id = f"{meta.game}-{meta.mod}%{meta.author}/{meta.repo}"
    if cache_id in system.VCACHE:
        log.debug(f"Using VCACHE for {cache_id}")
    else:
        system.VCACHE[cache_id] = format_file_data(data, meta)

    log.debug('Starting search...')
    result = search_nexus_file_data(system.VCACHE[cache_id], meta)  # just re-use Nexus's since we are using the same structure. might move the code in the future.
    log.debug(f"Number of search results for {id_string}: {len(result)}")
    log.debug('Search concluded!')

    return result


do_warning = True
async def init(id_string):
    global do_warning
    if do_warning:
        log.warning(f"RailroaderMods support is experimental and may not be actively maintained.")
        do_warning = False

    file_info = await fetch_file_info(id_string)
    if not file_info:
        log.error(f"Failed to fetch file info for {id_string}. Skipping update check.")
        return
    if file_info == 'offsite':
        return

    file_info = copy.deepcopy(file_info)

    aggregate = {
        'pending_fileids': [],
        'pending_files': []
    }

    moddat = data.base['mods'].find_one(modid=id_string)
    current_version = None
    if moddat:
        current_version = moddat['version']

    for file in file_info:
        if file['version_number'] == current_version and '--force' not in sys.argv:
            log.debug(f"No update available for {id_string} (current version: {current_version})")
            return

        aggregate['pending_files'].append(file['filename'])
        aggregate['pending_fileids'].append(file['id'])
        log.info(f"Update available for {id_string}: {file['version_number']} (current version: {current_version}) ({file['filename']})")
        
        if not await does_zipfile_exist(Path(system.DOWNLOADS_PATH, file['filename']), True, False) and \
           not await does_zipfile_exist(Path(system.CACHE_PATH, file['filename']), True, False):
            # TODO: Make this stream the download instead of doing it to what I assume is RAM first.
            response = await web.Client(f'https://railroadermods.com/api/v1/download/{file["id"]}', headers={"user-agent": "RailroaderModManager/RMM"}).async_get()
            with open(Path(system.CACHE_PATH, file['filename']), 'wb') as f:
                for chunk in response.iter_bytes():
                    if not chunk:
                        break
                    f.write(chunk)

    data.base['mods'].upsert({
        'modid': id_string,
        'name': file['filename'],
        'pending_filenames': json.dumps(aggregate['pending_files']),
        'pending_fileids': json.dumps(aggregate['pending_fileids']),
        'pending_version': file['version_number']
    }, ['modid'])

    pass