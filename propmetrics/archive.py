"""Bounded archive inspection; extract only into a new isolated directory."""

from pathlib import Path, PurePosixPath
import stat
import zipfile
import shutil
from dataclasses import dataclass


@dataclass(frozen=True)
class ArchiveLimits:
    compressed: int = 512 * 1024**2
    expanded: int = 2 * 1024**3
    members: int = 128
    ratio: int = 200


def extract_archive(
    archive: Path, destination: Path, *, limits=ArchiveLimits(), layer=None
):
    if archive.stat().st_size > limits.compressed:
        raise ValueError("archive_compressed_limit")
    with zipfile.ZipFile(archive) as z:
        members = z.infolist()
        if len(members) > limits.members:
            raise ValueError("archive_member_limit")
        seen = set()
        total = 0
        for m in members:
            p = PurePosixPath(m.filename)
            mode = stat.S_IFMT(m.external_attr >> 16)
            if (
                not p.parts
                or p.is_absolute()
                or ".." in p.parts
                or "\\" in m.filename
                or ":" in m.filename
                or mode not in (0, stat.S_IFREG, stat.S_IFDIR)
                or m.flag_bits & 1
            ):
                raise ValueError("unsafe_archive_member")
            name = p.as_posix().casefold()
            if name in seen:
                raise ValueError("duplicate_archive_member")
            seen.add(name)
            total += m.file_size
            if total > limits.expanded or m.file_size > limits.ratio * max(
                1, m.compress_size
            ):
                raise ValueError("archive_expansion_limit")
        shapes = sorted(n for n in seen if n.endswith(".shp"))
        if shapes or layer is not None:
            if layer is None and len(shapes) != 1:
                raise ValueError("ambiguous_layer")
            chosen = layer.casefold() if layer else shapes[0]
            if chosen not in shapes or any(
                chosen[:-4] + ext not in seen for ext in (".shx", ".dbf", ".prj")
            ):
                raise ValueError("missing_layer_sidecars")
        destination.mkdir(parents=True, exist_ok=False)
        try:
            expanded = 0
            for m in members:
                target = destination.joinpath(*PurePosixPath(m.filename).parts)
                if m.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with z.open(m) as source, target.open("xb") as out:
                    while chunk := source.read(1024 * 1024):
                        written += len(chunk)
                        expanded += len(chunk)
                        if written > m.file_size or expanded > limits.expanded:
                            raise ValueError("archive_expansion_limit")
                        out.write(chunk)
                if written != m.file_size:
                    raise ValueError("archive_size_mismatch")
        except BaseException:
            shutil.rmtree(destination)
            raise
