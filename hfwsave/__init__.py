"""hfwsave: read Horizon Forbidden West (PC) save files. Read-only, Python standard library only.

    import hfwsave
    header = hfwsave.read_header(path)          # title, kind, play time, level
    result = hfwsave.decode(path)               # result["tree"], result["coverage"], result["gaps"]
    proof = hfwsave.decode(path, strict=True)   # proof["ok"], proof["error"], proof["holes"]
"""
from .blocks import MissingBlock
from .decoder import Save, coverage, decode, decode_strict, map_reveal
from .ggds import default_save_dir, player_position, read_body, read_header, saves, thumbnail

__version__ = "0.3.1"
__all__ = ["Save", "coverage", "decode", "decode_strict", "map_reveal", "default_save_dir", "player_position",
           "read_body", "read_header", "saves", "thumbnail",
           "MissingBlock", "__version__"]
