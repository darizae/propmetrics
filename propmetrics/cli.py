"""Local read-only CLI. JSON diagnostics never mix with exported CSV bytes."""

import argparse
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import tempfile

from .client import APIClient, ClientError, OPS, fail, json_bytes
from .contracts import validate_bbox

SPEC_LIMIT = 65536


class Parser(argparse.ArgumentParser):
    def error(self, message):
        fail("invalid_request", "Invalid CLI arguments. Use --help for syntax.")


def read_spec(path):
    try:
        if path == "-":
            raw = sys.stdin.buffer.read(SPEC_LIMIT + 1)
        else:
            with Path(path).open("rb") as stream:
                raw = stream.read(SPEC_LIMIT + 1)
        if len(raw) > SPEC_LIMIT:
            fail("limit_exceeded", "Spec exceeds 64 KiB.", 413)

        def pairs(entries):
            result = {}
            for key, value in entries:
                if key in result:
                    raise ValueError("duplicate key")
                result[key] = value
            return result

        def nonfinite(_):
            raise ValueError("nonfinite")

        spec = json.loads(
            raw, object_pairs_hook=pairs, parse_float=Decimal, parse_constant=nonfinite
        )
        if not isinstance(spec, dict):
            raise ValueError("not object")
        if "bbox" in spec:
            spec["bbox"] = validate_bbox(spec["bbox"])
        return spec
    except (OSError, ValueError, UnicodeError, RecursionError, ArithmeticError):
        fail(
            "invalid_request",
            "Spec must be readable, strict JSON with no duplicate keys or nonfinite numbers.",
        )


def check_destination(path, force):
    if path.is_symlink() or (path.exists() and (not force or not path.is_file())):
        fail(
            "invalid_request",
            "Output already exists or is not a regular file; use --force only for regular files.",
        )


def stage(path, data):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".propmetrics-", delete=False
    ) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    return tmp


def publish(files, force=False):
    """Preflight both paths, then stage before publishing. Report partial pair explicitly."""
    staged = []
    published = 0
    try:
        if len({path.resolve() for path, _ in files}) != len(files):
            fail("invalid_request", "Output paths must differ.")
        for path, _ in files:
            check_destination(path, force)
        for path, data in files:
            staged.append((stage(path, data), path))
        for tmp, dest in staged:
            check_destination(dest, force)
            if force:
                os.replace(tmp, dest)
            else:
                # Atomic no-clobber publication even if destination races preflight.
                os.link(tmp, dest)
            published += 1
    except (OSError, ClientError) as exc:
        if published:
            fail(
                "internal_error",
                "Partial publication: CSV was written but its analysis artifact was not. Inspect the output files.",
                500,
            )
        if isinstance(exc, ClientError):
            raise
        fail(
            "internal_error",
            "Could not publish output; no staged file was published.",
            500,
        )
    finally:
        for tmp, _ in staged:
            tmp.unlink(missing_ok=True)


def parser():
    root = Parser(
        prog="propmetrics",
        description="Read-only land reference value analysis. Not transaction prices.",
    )
    commands = root.add_subparsers(dest="command", required=True)

    def json_flag(p):
        p.add_argument(
            "--json", action="store_true", help="Compact machine-readable JSON."
        )

    def page(p):
        p.add_argument("--page-size", type=int)
        p.add_argument("--cursor")

    def snapshot(p):
        p.add_argument("--snapshot-id", required=True)

    datasets = commands.add_parser("datasets").add_subparsers(
        dest="action", required=True
    )
    listing = datasets.add_parser("list")
    page(listing)
    json_flag(listing)
    show = datasets.add_parser("show")
    snapshot(show)
    json_flag(show)
    for name in ("municipalities", "land-uses"):
        listing = (
            commands.add_parser(name)
            .add_subparsers(dest="action", required=True)
            .add_parser("list")
        )
        snapshot(listing)
        listing.add_argument("--reference-date", required=True)
        if name == "municipalities":
            listing.add_argument("--q")
        page(listing)
        json_flag(listing)
    zone = commands.add_parser("zones").add_subparsers(dest="action", required=True)
    detail = zone.add_parser("get")
    snapshot(detail)
    for key in ("release-id", "reference-date", "source-zone-id"):
        detail.add_argument("--" + key, required=True)
    json_flag(detail)
    for p in (
        zone.add_parser("query"),
        *(commands.add_parser(op) for op in ("aggregate", "distribution", "compare")),
    ):
        p.add_argument("--spec", required=True)
        json_flag(p)
    export = commands.add_parser("export")
    export.add_argument("--operation", choices=OPS, required=True)
    export.add_argument("--spec", required=True)
    output = export.add_mutually_exclusive_group()
    output.add_argument("--output", type=Path)
    output.add_argument("--artifact-output", type=Path)
    export.add_argument("--force", action="store_true")
    json_flag(commands.add_parser("methodology"))
    return root


def run(argv=None):
    args = vars(parser().parse_args(argv))
    command = args.pop("command")
    args.pop("action", None)
    compact = args.pop("json", False)
    client = APIClient()
    if command == "export":
        result = client.export(
            dict(
                operation=args["operation"], spec=read_spec(args["spec"]), format="csv"
            )
        )
        raw = result["csv"].encode("utf-8")
        metadata = json_bytes(result["artifact"])
        if args["output"]:
            path = args["output"]
            publish(
                [(path, raw), (path.with_suffix(".analysis.json"), metadata)],
                args["force"],
            )
        else:
            if args["artifact_output"]:
                publish([(args["artifact_output"], metadata)], args["force"])
            sys.stdout.buffer.write(raw)
        return
    if "spec" in args:
        result = client.call(OPS[command], read_spec(args["spec"]))
    else:
        tool = {
            "datasets": "list_datasets",
            "municipalities": "list_municipalities",
            "land-uses": "list_land_uses",
            "zones": "get_zone",
            "methodology": "get_methodology",
        }[command]
        result = client.call(tool, {k: v for k, v in args.items() if v is not None})
    if compact:
        sys.stdout.buffer.write(json_bytes(result))
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))


def main(argv=None):
    try:
        run(argv)
        return 0
    except ClientError as exc:
        sys.stderr.buffer.write(json_bytes(exc.envelope))
        if exc.status in (400, 413, 415, 422):
            return 2
        if exc.status == 404:
            return 3
        if exc.status in (429, 503, 504):
            return 4
        return 1
    except (OSError, ValueError):
        print(
            '{"error":{"code":"internal_error","message":"Unexpected local I/O failure."}}',
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
