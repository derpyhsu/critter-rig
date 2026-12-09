"""Built-in ops. Each op lives in its own file and registers itself.

To add an op: add a file here, import it below, and add tests (spec §8.6).
"""

from .base import REGISTRY  # noqa: F401
from . import wave, translate, rotate, scale, shake, curl, roll, fin_flutter, bulge  # noqa: F401
from . import gait, body_bob, reach, leg_curl, knee_turn, look, rear_up, grip  # noqa: F401
