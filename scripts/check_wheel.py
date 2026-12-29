"""Run with a clean interpreter containing only the installed wheel and runtime deps."""

from importlib.resources import files
from importlib.util import find_spec

import iota_macro as sdk

pkg = files(sdk)
assert pkg.joinpath("py.typed").is_file()
assert pkg.joinpath("_iota", "_generated.py").is_file()
assert all(hasattr(sdk, name) for name in sdk.__all__)
assert find_spec("datamodel_code_generator") is None
assert find_spec("pytest") is None
seq = sdk.Timeline()
with seq.hold("B"):
    seq.press("UP", duration=sdk.ms(200))
seq.wait(sdk.ms(300))
assert seq.duration == sdk.s(0.5)
print(f"wheel OK: {pkg}, {len(sdk.__all__)} exported names")
