"""Reads a port.json the way PortMaster-New does (from its tools/libs/util.py), so ports.json comes out the same."""
import json
import pathlib

from pathlib import Path

PORT_INFO_ROOT_ATTRS = {
    'version': 4,
    'name': None,
    'items': None,
    'items_opt': None,
    'attr': {},
    }

PORT_INFO_ATTR_ATTRS = {
    'title': "",
    'desc': "",
    'desc_md': None,
    'inst': "",
    'inst_md': None,
    'genres': [],
    'porter': [],
    'image': None,
    'rtr': False,
    'exp': False,
    'runtime': [],
    'min_glibc': "",
    'reqs': [],
    'arch': [],
    }


PORT_INFO_GENRES = [
    "action",
    "adventure",
    "arcade",
    "casino/card",
    "fps",
    "platformer",
    "puzzle",
    "racing",
    "rhythm",
    "rpg",
    "simulation",
    "sports",
    "strategy",
    "visual novel",
    "other",
    ]


MESSAGES = {}
def error(port_name, message):
    MESSAGES.setdefault(port_name, {'errors': [], 'warnings': []})
    MESSAGES[port_name]['errors'].append(message)


def warning(port_name, message):
    MESSAGES.setdefault(port_name, {'errors': [], 'warnings': []})
    MESSAGES[port_name]['warnings'].append(message)


def port_info_load(raw_info, source_name=None, do_default=False):
    if isinstance(raw_info, pathlib.PurePath):
        if source_name is None:
            source_name = str(raw_info)

        with raw_info.open('r') as fh:
            try:
                info = json.load(fh)

                if not isinstance(info, dict):
                    error(source_name, f"Unable to load {str(raw_info)}: bad json file")
                    info = None

            except json.decoder.JSONDecodeError as err:
                error(source_name, f"Unable to load {str(raw_info)}: {err}")
                info = None

            if info is None or not isinstance(info, dict):
                if do_default:
                    info = {}
                else:
                    return None

    elif isinstance(raw_info, str):
        if raw_info.strip().startswith('{') and raw_info.strip().endswith('}'):
            if source_name is None:
                source_name = "<str>"

            try:
                info = json.loads(raw_info)

                if not isinstance(info, dict):
                    error(source_name, f"Unable to load port.json: bad json file")
                    info = None

            except json.decoder.JSONDecodeError as err:
                error(source_name, f"Unable to load port.json: {err}")
                info = None

            if info is None:
                if do_default:
                    info = {}

                else:
                    return None

        elif Path(raw_info).is_file():
            if source_name is None:
                source_name = raw_info

            with open(raw_info, 'r') as fh:
                try:
                    info = json.load(fh)

                    if not isinstance(info, dict):
                        error(source_name, f"Unable to load {raw_info}: bad json file")
                        info = None

                except json.decoder.JSONDecodeError as err:
                    error(source_name, f"Unable to load {raw_info}: {err}")
                    info = None

                if info is None:
                    if do_default:
                        info = {}

                    else:
                        return None

        else:
            if source_name is None:
                source_name = "<str>"

            if do_default:
                info = {}

            else:
                error(source_name, f'Unable to load port_info: {raw_info!r}')
                return None

    elif isinstance(raw_info, dict):
        if source_name is None:
            source_name = "<dict>"

        info = raw_info

    else:
        if do_default:
            info = {}

        else:
            error(source_name, f'Unable to load port_info: {raw_info!r}')
            return None

    # This is a bizzare one, it turns out some versions are strings?!
    if isinstance(info.get('version', None), str):
        info['version'] = int(info['version'])

    if info.get('version', None) == 1 or 'source' in info:
        # Update older json version to the newer one.
        info = info.copy()
        if isinstance(info['source'], str):
            info['name'] = info['source'].rsplit('/', 1)[-1]
            del info['source']

        info['version'] = 2

        if info.get('md5', None) is not None:
            info['status'] = {
                'source': "Unknown",
                'md5': info['md5'],
                'status': "Unknown",
                }
            del info['md5']

    # WHOOPS! :O
    if info.get('attr', {}).get('runtime', None) == "blank":
        info['attr']['runtime'] = None

    if isinstance(info.get('attr', {}).get('porter'), str):
        info['attr']['porter'] = [info['attr']['porter']]

    if isinstance(info.get('attr', {}).get('reqs', None), dict):
        info['attr']['reqs'] = [
            key
            for key in info['attr']['reqs']]

    # Version 3 to 4
    if info.get('version', None) == 3:
        info['version'] = 4

        if info['attr']['runtime'] is None:
            info['attr']['runtime'] = []

        elif isinstance(info['attr']['runtime'], str):
            info['attr']['runtime'] = [ info['attr']['runtime'] ]

    # Catch errors because who fucking uses version numbers.
    if info.get('attr', {}).get('runtime', []) == None:
        info['attr']['runtime'] = []

    if isinstance(info.get('attr', {}).get('runtime', []), str):
        info['attr']['runtime'] = [ info['attr']['runtime'] ]

    # This strips out extra stuff
    port_info = {}

    for attr, attr_default in PORT_INFO_ROOT_ATTRS.items():
        if isinstance(attr_default, (dict, list)):
            attr_default = attr_default.copy()

        port_info[attr] = info.get(attr, attr_default)

    for attr, attr_default in PORT_INFO_ATTR_ATTRS.items():
        if isinstance(attr_default, (dict, list)):
            attr_default = attr_default.copy()

        port_info['attr'][attr] = info.get('attr', {}).get(attr, attr_default)

    if port_info['attr']['image'] == None:
        port_info['attr']['image'] = {}

    if isinstance(port_info['items'], list):
        i = 0
        while i < len(port_info['items']):
            item = port_info['items'][i]
            if item.startswith('/'):
                warning(source_name, f"port_info['items'] contains bad name {item!r}")
                del port_info['items'][i]
                continue

            if item.startswith('../'):
                warning(source_name, f"port_info['items'] contains bad name {item!r}")
                del port_info['items'][i]
                continue

            if '/../' in item:
                warning(source_name, f"port_info['items'] contains bad name {item!r}")
                del port_info['items'][i]
                continue

            if item == "":
                warning(source_name, f"port_info['items'] contains bad name {item!r}")
                del port_info['items'][i]

            i += 1

    if isinstance(port_info['items_opt'], list):
        i = 0
        while i < len(port_info['items_opt']):
            item = port_info['items_opt'][i]
            if item.startswith('/'):
                warning(source_name, f"port_info['items_opt'] contains bad name {item}")
                del port_info['items_opt'][i]
                continue

            if item.startswith('../'):
                warning(source_name, f"port_info['items_opt'] contains bad name {item}")
                del port_info['items_opt'][i]
                continue

            if '/../' in item:
                warning(source_name, f"port_info['items_opt'] contains bad name {item}")
                del port_info['items_opt'][i]
                continue

            if item == "":
                warning(source_name, f"port_info['items'] contains bad name {item!r}")
                del port_info['items_opt'][i]

            i += 1

        if port_info['items_opt'] == []:
            port_info['items_opt'] = None

    if isinstance(port_info['attr'].get('genres', None), list):
        genres = port_info['attr']['genres']
        port_info['attr']['genres'] = []

        for genre in genres:
            if genre.casefold() in PORT_INFO_GENRES:
                port_info['attr']['genres'].append(genre.casefold())

            else:
                warning(source_name, f"port_info['attr']['genres'] contains bad genre {genre}")

    if port_info['attr']['image'] == None:
        port_info['attr']['image'] = {}

    if port_info['attr']['runtime'] == "blank":
        port_info['attr']['runtime'] = None

    if port_info['attr']['rtr'] is not False and port_info['attr']['inst'] in ("", None):
        port_info['attr']['inst'] = "Ready to run."

    return port_info
