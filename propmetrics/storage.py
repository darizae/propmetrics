"""Immutable releases/snapshots and an atomic catalog pointer. Local operator only."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from .identity import canonical, digest, file_digest


def load_json(path):
    return json.loads(path.read_bytes())


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def hash_id(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(prefix + r"-[0-9a-f]{64}", value):
        raise ValueError("invalid_identity")
    return value


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()

    @contextmanager
    def writer(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with (self.root / ".writer.lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def release_path(self, release_id):
        return self.root / "releases" / hash_id(release_id, "r1")

    def release(self, release_id):
        path = self.release_path(release_id)
        manifest = load_json(path / "manifest.json")
        if (
            manifest["release_id"] != release_id
            or "r1-" + digest(manifest["identity"]) != release_id
        ):
            raise ValueError("corrupt_release_identity")
        for name in (
            "zones.parquet",
            "quality.json",
            "dictionary.json",
            "lineage.json",
        ):
            if file_digest(path / name) != manifest["artifacts"][name]:
                raise ValueError("corrupt_release_artifact")
        return manifest

    def _read_snapshot(self, snapshot_id):
        path = self.root / "snapshots" / (hash_id(snapshot_id, "s1") + ".json")
        obj = load_json(path)
        if (
            obj["snapshot_id"] != snapshot_id
            or "s1-" + digest(obj["identity"]) != snapshot_id
        ):
            raise ValueError("corrupt_snapshot_identity")
        identity = obj["identity"]
        if (
            digest(obj["compatibility"]) != identity["compatibility_sha256"]
            or digest(obj["default_cohorts"]) != identity["default_cohorts_sha256"]
        ):
            raise ValueError("corrupt_snapshot_metadata")
        for rid in identity["release_ids"]:
            manifest = self.release(rid)
            if digest(manifest) != obj["release_manifest_sha256"][rid]:
                raise ValueError("corrupt_release_manifest")
        return obj

    def snapshot(self, snapshot_id, *, catalog=None):
        if catalog is None:
            _, catalog = self.catalog()
        if snapshot_id not in catalog["snapshots"]:
            raise ValueError("snapshot_not_retained")
        obj = self._read_snapshot(snapshot_id)
        if digest(obj) != catalog["snapshot_sha256"][snapshot_id]:
            raise ValueError("corrupt_snapshot_manifest")
        return obj

    def catalog(self):
        pointer = load_json(self.root / "active.json")
        generation = hash_id(pointer["generation"], "g1")
        obj = load_json(self.root / "catalogs" / (generation + ".json"))
        if (
            "g1-" + digest(obj) != generation
            or obj["active_snapshot_id"] not in obj["snapshots"]
            or set(obj["snapshots"]) != set(obj["snapshot_sha256"])
        ):
            raise ValueError("corrupt_catalog")
        return generation, obj

    def active(self):
        _, catalog = self.catalog()
        return self.snapshot(catalog["active_snapshot_id"], catalog=catalog)

    def publish(self, release_ids, *, compatibility=None, default_cohorts=None):
        """Publish a reviewed synthetic snapshot; official gate deliberately closed."""
        with self.writer():
            release_ids = sorted(set(release_ids))
            if not release_ids:
                raise ValueError("empty_snapshot")
            dates, manifests = {}, {}
            for rid in release_ids:
                m = self.release(rid)
                if m["identity"]["data_kind"] != "synthetic":
                    raise ValueError("official_promotion_not_implemented")
                if load_json(self.release_path(rid) / "quality.json")["rejected_count"]:
                    raise ValueError("candidate_has_rejects")
                manifests[rid] = digest(m)
                for day in m["reference_dates"]:
                    if day in dates:
                        raise ValueError("overlapping_reference_dates")
                    dates[day] = rid
            compatibility = compatibility if compatibility is not None else []
            default_cohorts = default_cohorts if default_cohorts is not None else []
            identity = dict(
                data_kind="synthetic",
                release_ids=release_ids,
                date_releases=[
                    dict(reference_date=d, release_id=dates[d]) for d in sorted(dates)
                ],
                compatibility_sha256=digest(compatibility),
                default_cohorts_sha256=digest(default_cohorts),
                catalog_schema_version="1",
            )
            sid = "s1-" + digest(identity)
            snapshot = dict(
                snapshot_id=sid,
                identity=identity,
                compatibility=compatibility,
                default_cohorts=default_cohorts,
                release_manifest_sha256=manifests,
            )
            path = self.root / "snapshots" / (sid + ".json")
            if path.exists():
                if load_json(path) != snapshot:
                    raise ValueError("immutable_snapshot_collision")
            else:
                atomic_json(path, snapshot)
            self._activate(sid, add=True)
            return sid

    def _activate(self, sid, *, add=False):
        snapshot = self._read_snapshot(sid)
        if (self.root / "active.json").exists():
            _, previous = self.catalog()
            snapshots = previous["snapshots"]
            hashes = dict(previous["snapshot_sha256"])
        else:
            snapshots = []
            hashes = {}
        if not add and sid not in snapshots:
            raise ValueError("snapshot_not_retained")
        sha = digest(snapshot)
        if sid in hashes and hashes[sid] != sha:
            raise ValueError("immutable_snapshot_collision")
        hashes[sid] = sha
        obj = dict(
            active_snapshot_id=sid, snapshots=sorted(hashes), snapshot_sha256=hashes
        )
        generation = "g1-" + digest(obj)
        path = self.root / "catalogs" / (generation + ".json")
        if path.exists() and load_json(path) != obj:
            raise ValueError("immutable_catalog_collision")
        if not path.exists():
            atomic_json(path, obj)
        atomic_json(self.root / "active.json", {"generation": generation})

    def rollback(self, sid):
        with self.writer():
            self._activate(sid)
