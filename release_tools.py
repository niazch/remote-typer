"""Small helpers used by the release workflow.

python release_tools.py winversion 2.1   -> writes windows_version_info.txt
"""
import sys

CREATOR = "Niaz Chalabianloo"
YEAR = "2026"


def winversion(ver):
    parts = [int(p) for p in ver.strip().split(".")][:4]
    parts += [0] * (4 - len(parts))
    t = tuple(parts)
    dotted = ".".join(str(p) for p in parts[:3])
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{CREATOR}'),
      StringStruct('FileDescription', 'Remote Typer'),
      StringStruct('FileVersion', '{dotted}'),
      StringStruct('InternalName', 'RemoteTyper'),
      StringStruct('LegalCopyright', 'Copyright (C) {YEAR} {CREATOR}. All rights reserved.'),
      StringStruct('OriginalFilename', 'RemoteTyper.exe'),
      StringStruct('ProductName', 'Remote Typer'),
      StringStruct('ProductVersion', '{dotted}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    with open("windows_version_info.txt", "w", encoding="utf-8") as f:
        f.write(text)
    print("wrote windows_version_info.txt for", dotted)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "winversion":
        winversion(sys.argv[2])
    else:
        sys.exit(__doc__)
