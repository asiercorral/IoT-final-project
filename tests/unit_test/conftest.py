"""The tests in this folder talk to the Grove modules, so they only run on the Pi.

On a laptop the grove library is missing; pytest then skips this folder
instead of stopping the whole run with import errors.
"""

import importlib.util

collect_ignore_glob = [] if importlib.util.find_spec("grove") else ["test_*.py"]