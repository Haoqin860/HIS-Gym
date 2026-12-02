"""Stage a checksum-pinned Xvfb runtime without installing system packages."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile


MIRROR = "https://mirrors.ustc.edu.cn/ubuntu"
PACKAGES = (
    ("pool/universe/x/xorg-server/xvfb_21.1.12-1ubuntu1.5_amd64.deb",
     "fe29208e58785efdda1f5c49dad7923c70403f76f9b559c045248921033e193f"),
    ("pool/main/x/xorg-server/xserver-common_21.1.12-1ubuntu1.5_all.deb",
     "90ac3bbd61e8f7b60c81abf6831a82eadcc2f6e30841c0a12b3eb71517d2739f"),
    ("pool/main/libx/libxfont/libxfont2_2.0.6-1build1_amd64.deb",
     "1d5653c395f17f48473fce56cdab30eed16aac017359e6d2c34bc402d85197a0"),
    ("pool/main/libf/libfontenc/libfontenc1_1.1.8-1build1_amd64.deb",
     "0c5d57211cac9659e7f4c856f5e1922c4a522fe8bcf5776e9707b2811f965702"),
)
WRAPPER = """#!/bin/sh
set -eu
prefix=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export LD_LIBRARY_PATH="$prefix/usr/lib/x86_64-linux-gnu"
exec "$prefix/usr/bin/Xvfb" "$@"
"""


def prepare_xvfb(project):
    parent = project / "his-gym-experiments" / "runtime"
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if parent.resolve() != parent:
        raise RuntimeError("Unexpected link in display runtime destination")
    installed = parent / "xvfb-21.1.12-1ubuntu1.5"
    launcher = installed / "launch"
    if launcher.is_file() and launcher.read_text() == WRAPPER and os.access(launcher, os.X_OK):
        return launcher

    with tempfile.TemporaryDirectory(prefix="xvfb-", dir=parent) as staging:
        work = Path(staging)
        extract = work / "extract"
        extract.mkdir()
        for source, expected in PACKAGES:
            package = work / Path(source).name
            subprocess.run([
                "curl", "-fsSL", "--connect-timeout", "8", "--max-time", "90", "--retry", "2",
                "-o", str(package), f"{MIRROR}/{source}",
            ], check=True)
            with package.open("rb") as data:
                if hashlib.file_digest(data, "sha256").hexdigest() != expected:
                    raise RuntimeError("Display package checksum mismatch")
            # The host UID is mapped on the project filesystem; extraction must not chown it.
            command = subprocess.Popen(["dpkg-deb", "--fsys-tarfile", str(package)], stdout=subprocess.PIPE)
            try:
                subprocess.run(["tar", "--no-same-owner", "-x", "-C", str(extract)],
                               stdin=command.stdout, check=True)
            finally:
                command.stdout.close()
                status = command.wait()
            if status:
                raise RuntimeError("Display package extraction failed")

        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = str(extract / "usr/lib/x86_64-linux-gnu")
        libs = subprocess.check_output(["ldd", str(extract / "usr/bin/Xvfb")], env=env, text=True)
        if "not found" in libs:
            raise RuntimeError("Display runtime misses host libraries")
        script = extract / "launch"
        script.write_text(WRAPPER)
        script.chmod(0o755)
        try:
            extract.rename(installed)
        except OSError:
            if not launcher.is_file() or launcher.read_text() != WRAPPER:
                raise
    return launcher
