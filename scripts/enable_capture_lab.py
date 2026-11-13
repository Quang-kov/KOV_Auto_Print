"""Enable scoped capture in a private simulation/remote config; preserve all existing keys."""
import argparse
import json
import os
import secrets
import tempfile
from pathlib import Path
from printer_support.config import Settings


def enable(path):
    path = Path(path)
    config = json.loads(path.read_text(encoding='utf-8-sig'))
    if config.get('mode') not in {'simulation', 'windows_remote'}:
        raise ValueError('Use a separate capture-lab simulation/remote config; do not change the local printer lab')
    if not config.get('capture_token'):
        config['capture_token'] = secrets.token_urlsafe(36)
    config['capture_enabled'] = True
    Settings(**config)
    fd, temporary = tempfile.mkstemp(prefix='capture-config-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as output:
            json.dump(config,output,indent=2)
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)
    return {'capture_enabled': True, 'mode': config['mode'],
            'rpa_remote_enabled': config.get('rpa_remote_enabled',False)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',default='runtime/capture-lab/config.json')
    args = parser.parse_args()
    print(json.dumps(enable(args.config)))
    print('Private config updated. Tokens not printed. Server still needs to be started; capture does not run a job.')


if __name__ == '__main__':main()
