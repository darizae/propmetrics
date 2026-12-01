"""Opaque local signed pagination tokens."""

import base64
import hashlib
import hmac
import json
from .identity import canonical
from .contracts import ContractError


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(value):
    data = base64.b64decode(
        value + "=" * (-len(value) % 4), altchars=b"-_", validate=True
    )
    if b64(data) != value:
        raise ValueError("noncanonical")
    return data


class Cursors:
    def __init__(self, secret):
        self.secret = secret

    def encode(self, scope, position):
        raw = canonical({"scope": scope, "position": position})
        return b64(raw) + "." + b64(hmac.digest(self.secret, raw, hashlib.sha256))

    def decode(self, cursor, scope):
        try:
            if len(cursor) > 2048:
                raise ValueError("too_long")
            payload, signature = cursor.split(".")
            raw = unb64(payload)
            if not hmac.compare_digest(
                unb64(signature), hmac.digest(self.secret, raw, hashlib.sha256)
            ):
                raise ValueError("signature")
            obj = json.loads(raw)
            if obj["scope"] != scope:
                raise ValueError("scope")
            return obj["position"]
        except (ValueError, KeyError, TypeError, UnicodeError):
            raise ContractError(
                "invalid_cursor", "cursor", "invalid_or_expired"
            ) from None

    def page(
        self, items, scope, size, cursor, *, transform=lambda x: x, fits=lambda x: True
    ):
        scope = {"v": 1, "scope": scope, "page_size": size}
        start = self.decode(cursor, scope) if cursor is not None else 0
        if type(start) is not int or not 0 <= start <= len(items):
            raise ContractError("invalid_cursor", "cursor", "invalid_position")

        def result(rows, end):
            return dict(
                items=rows,
                has_more=end < len(items),
                next_cursor=self.encode(scope, end) if end < len(items) else None,
            )

        rows = []
        for pos in range(start, min(start + size, len(items))):
            candidate = [*rows, transform(items[pos])]
            if not fits(result(candidate, pos + 1)):
                if not rows:
                    raise ContractError("limit_exceeded", "response", "max_json_bytes")
                break
            rows = candidate
        return result(rows, start + len(rows))
