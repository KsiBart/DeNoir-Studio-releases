"""Download the models one swap needs, run with FaceFusion's own Python when it is installed.

    <facefusion>/.venv/bin/python facefusion_models.py headless-run --processors ...   (cwd = the FaceFusion folder)

It takes a swap's own command line and stops where the swap would start: FaceFusion's checks before a run, which verify
its content check and fetch what is missing. Its `force-download` is no use here: also with `--download-scope lite` it
fetches every model of every processor (42 GB on 2026-12-28; ageing, colouring, lip sync, faces of real people), and this
app calls two processors. Another swap model picked in Settings comes with its first swap, through the same checks.
Exit 0 when everything is there. Kept free of app imports: it runs outside the app's environment.
"""

import os
import sys

sys.path[0] = os.getcwd()  # FaceFusion's package, not this folder's facefusion.py
os.environ["OMP_NUM_THREADS"] = "1"  # as facefusion.py

from facefusion import core, logger, state_manager
from facefusion.args import apply_args
from facefusion.program import create_program

if __name__ == "__main__":
    ready = core.pre_check()
    if ready:
        apply_args(vars(create_program().parse_args()), state_manager.init_item)
        logger.init(state_manager.get_item("log_level"))
        ready = core.common_pre_check() and core.processors_pre_check()
    sys.exit(0 if ready else 1)
