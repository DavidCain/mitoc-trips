"""Views are broken up, loosely grouped by purpose."""
# I really should move away from `import *` and do imports explicitly.

from .account import *  # ruff: ignore[star-import]
from .applications import *  # ruff: ignore[star-import]
from .duplicates import *  # ruff: ignore[star-import]
from .itinerary import *  # ruff: ignore[star-import]
from .leaders import *  # ruff: ignore[star-import]
from .membership import *  # ruff: ignore[star-import]
from .participant import *  # ruff: ignore[star-import]
from .preferences import *  # ruff: ignore[star-import]
from .privacy import *  # ruff: ignore[star-import]
from .signup import *  # ruff: ignore[star-import]
from .stats import *  # ruff: ignore[star-import]
from .trips import *  # ruff: ignore[star-import]
from .winter_school import *  # ruff: ignore[star-import]
