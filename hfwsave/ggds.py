"""
Container layer of Horizon Forbidden West PC saves (Decima engine): files start with "GGDS". Read-only.

  0x000  "GGDS", u32 version, u32 constant, u32 body_size, u32 png_size
  0x014  title  (char[128])  "<tracked quest> - Level <n> - h:mm:ss"
  0x094  kind   (char[256])  "Manual Save" / "Autosave" / ...
  0x194  body   (body_size)  build string, object stream, embedded schema, string table, GUID table
  ...    PNG thumbnail (png_size), runs to the end of the file

This module reads the header, the thumbnail, the player position, splits the body into its sections and reads the
GUID table. The object stream is decoded by hfwsave.decoder. Format description: docs/FORMAT.md.
"""
import os
import re
import struct
from pathlib import Path

KINDS = ("manualsave", "quicksave", "autosave", "courtesysave", "preencountersave")
BODY_OFFSET = 0x194  # the header ends here
SAVE_DIR_ENV = "HFWSAVE_SAVE_DIR"
GAME_FOLDER = "Horizon Forbidden West Complete Edition"


def documents_dir():
    """The Documents folder as Windows knows it. It can be moved, for example into OneDrive or to another drive.
    -> Path, or None (not Windows, or Windows does not say)."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

        # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
        folder = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
        out = ctypes.c_wchar_p()
        ask = ctypes.windll.shell32.SHGetKnownFolderPath
        ask.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        result = ask(ctypes.byref(folder), 0, None, ctypes.byref(out))
        path = out.value
        ctypes.windll.ole32.CoTaskMemFree(out)
        if result == 0 and path:
            return Path(path)
    except (OSError, AttributeError, ValueError):
        pass
    try:
        import winreg
        key = "Software/Microsoft/Windows/CurrentVersion/Explorer/User Shell Folders".replace("/", chr(92))
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, "Personal")[0]))
    except (OSError, ImportError):
        return None


def default_save_dir():
    """The folder that holds the saves (one sub-folder per user):
    1. $HFWSAVE_SAVE_DIR, always taken as given
    2. the game's folder in the Documents folder Windows reports
    3. the game's folder in ~/Documents
    Of 2 and 3 the first that exists counts; if neither exists, 2 (or 3 outside Windows)."""
    env = os.environ.get(SAVE_DIR_ENV)
    if env:
        return Path(env).expanduser()
    documents = documents_dir()
    candidates = [documents / GAME_FOLDER] if documents else []
    candidates.append(Path("~/Documents").expanduser() / GAME_FOLDER)
    return next((c for c in candidates if c.is_dir()), candidates[0])


def read_header(path):
    with open(path, "rb") as f:
        head = f.read(0x1b4)
    magic, ver, constant, body, png = struct.unpack_from("<4sIIII", head, 0)
    if magic != b"GGDS":
        raise ValueError("not a GGDS save")
    cstr = lambda o, n: head[o:o + n].split(b"\0", 1)[0].decode("utf-8", "replace")
    title, kind, build = cstr(0x14, 128), cstr(0x94, 256), cstr(0x194, 32)
    # "The Sea of Sands - Level 20 - 15:29:16" or "The Dying Lands - Boss Battle Autosave - 13:56:01"
    m = re.match(r"(.*?) - (.*) - (\d+):(\d\d):(\d\d)$", title)
    out = {"file": Path(path).name, "title": title, "kind": kind, "build": build,
           "version": ver, "constant": constant,
           "body_size": body, "png_size": png, "mtime": int(Path(path).stat().st_mtime)}
    if m:
        h, mi, s = int(m[3]), int(m[4]), int(m[5])
        out.update(quest=m[1], playtime_s=h * 3600 + mi * 60 + s)  # tracked quest, e.g. "Signal Spike"
        lv = re.fullmatch(r"Level (\d+)", m[2])
        if lv:
            out["level"] = int(lv[1])
        else:
            out["note"] = m[2]
    return out


def player_position(body):
    """World position (x, y, z) as doubles at the start of the object stream. Autosaves keep the position of the
    last save point, not the live position."""
    x, y, z = struct.unpack_from("<3d", body, 0x200)
    return [round(x, 2), round(y, 2), round(z, 2)]


# ---------------------------------------------------------------- GUID table
# 257 groups (the first is empty), each = varint count + count x 16-byte GUID.
# A 2-byte GUID reference in the object stream is (index, bucket) -> groups[1 + bucket][index].
# The raw reference shifts between saves when GUIDs get inserted; the resolved GUID is stable.
def guid_table(body):
    lo, hi = sections(body)["guids"]
    d, o, groups = body[lo:hi], 0, []
    while o < len(d):
        c, o = varint(d, o)
        groups.append([d[o + 16 * k:o + 16 * k + 16] for k in range(c)])
        o += 16 * c
    return groups


def varint(d, o):
    """Compact ints: < 0x80 one byte; 0x81 + u16 LE; 0x82 + u32 LE (assumed)."""
    c = d[o]
    if c < 0x80:
        return c, o + 1
    if c == 0x81:
        return int.from_bytes(d[o + 1:o + 3], "little"), o + 3
    if c == 0x82:
        return int.from_bytes(d[o + 1:o + 5], "little"), o + 5
    return c, o + 1


def read_body(path):
    hdr = read_header(path)
    with open(path, "rb") as f:
        f.seek(BODY_OFFSET)
        return hdr, f.read(hdr["body_size"])


def sections(body):
    """
    Split a save body into its parts (offsets into body). Nothing is compressed or encrypted:
      0x000            build string + fixed header (player transform doubles etc.)
      0x1fc            OBJECTS: varint-encoded RTTI object stream (low entropy)
      trailer[-2]+0x1fc  "table2": the end of the objects, the object index and the schema's type list
      schema           the key is historical: it starts shortly before the string table (u32 size, 0x2000), then
                       strtab_size bytes of NUL-separated type/field names. Ref list and string table header sit
                       in front of it (docs/FORMAT.md "Blocks around the schema")
      name index       u32 n, n x (u32 hash, u32 offset into strtab)
      GUIDS            deduplicated 16-byte GUIDs in count-prefixed groups
      trailer          last 8 bytes: u32 a, u32 b  (a + 0x1fc = second table, b + 0x1fc + 508 ~ schema)
    """
    i = body.find(b"AlwaysLoadedStreamingStrategyInstance")
    if i < 0:
        raise ValueError("schema not found")
    strtab_size = struct.unpack_from("<I", body, i - 4)[0]
    schema = i - 13
    idx = i + strtab_size
    n = struct.unpack_from("<I", body, idx)[0]
    guids = idx + 4 + n * 8
    a, b = struct.unpack_from("<II", body, len(body) - 8)
    names = body[i:i + strtab_size].split(b"\0")
    return {
        "objects": (0x1fc, a + 0x1fc), "table2": (a + 0x1fc, schema), "schema": (schema, idx),
        "name_index": (idx, guids), "guids": (guids, len(body) - 8), "trailer": (a, b),
        "names": [s.decode("ascii", "replace") for s in names if s],
    }


def thumbnail(path):
    hdr = read_header(path)
    with open(path, "rb") as f:
        f.seek(0x194 + hdr["body_size"])
        data = f.read(hdr["png_size"])
    return data if data.startswith(b"\x89PNG") else None


def saves(folder):
    """All save files in a profile folder (or its single sub-folder per Steam user), newest first."""
    folder = Path(folder).expanduser()
    files = [p for p in folder.rglob("*.dat") if p.stem.rstrip("0123456789") in KINDS]
    out = []
    for p in files:
        try:
            out.append(read_header(p) | {"path": str(p)})
        except (OSError, ValueError, struct.error):
            pass
    return sorted(out, key=lambda s: -s["mtime"])
