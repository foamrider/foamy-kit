"""Exercise FoamyExternalEditor's wire protocol through an isolated Python child."""

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import harness, run_shell, synced_demo

CHILD = """import json
import sys

request = json.loads(sys.stdin.buffer.readline(4097))
case = request['section']
if case in ('unicode', 'warnings'):
    if case == 'warnings':
        print('GTK warning. ' * 400, file=sys.stderr, flush=True)
    assert request['values']['name'] == 'Åse 🤝'
    print(json.dumps({'name': request['values']['name']}))
elif case == 'overflow':
    print(' ' * 4096 + '{}')
elif case == 'nonfinite':
    print('{"quantity":1e400}')
elif case == 'duplicate':
    print('{"name":"first","name":"second"}')
elif case == 'failed':
    print('{"name":"discard this value"}')
    sys.exit(1)
"""


def main():
    plugin = synced_demo(["FoamyExternalEditor"])
    try:
        script = plugin / "example editor.py"
        script.write_text(CHILD)
        results = [
            run_shell("ExternalEditor.qml", host, plugin, host, {"EDITOR_SCRIPT": str(script)})
            for host in harness.available_hosts(what="external editor")
        ]
        return 0 if all(results) else 1
    finally:
        shutil.rmtree(plugin.parent)


if __name__ == "__main__":
    sys.exit(main())
