#!/usr/bin/env python3
"""In-memory Preflight Staging Cache for netark_record (schemas/preflight_cache.py)."""

from __future__ import annotations

from collections import OrderedDict
import copy
from pathlib import Path
import re
import secrets
import time
from typing import Any, Callable, Dict, Optional, Tuple

DEFAULT_TTL_SECONDS: float = 900.0
DEFAULT_MAX_ENTRIES: int = 32
TOKEN_PREFIX: str = "pf_"
_TOKEN_RE = re.compile(r"^pf_[0-9a-f]{16}$")
_STAGING_EXCLUDED_KEYS = frozenset({"mode", "preflight_token"})


def _workspace_key(root: Path) -> str:
    return str(Path(root).resolve())


def _is_valid_token_format(token: Any) -> bool:
    return isinstance(token, str) and bool(_TOKEN_RE.fullmatch(token))


class PreflightStagingCache:
    """Process-local LRU+TTL cache staging raw netark_record preflight args bound to workspace root."""

    def __init__(
        self,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        """Initialize staging cache bounds and optional monotonic clock."""
        self._ttl = max(0.0, float(ttl_seconds))
        self._max_entries = max(1, int(max_entries))
        self._clock: Callable[[], float] = clock or time.monotonic
        self._entries: OrderedDict[str, Tuple[str, float, Dict[str, Any]]] = OrderedDict()

    def _prune_expired(self, now: float) -> None:
        expired = [tok for tok, (_, exp, _) in self._entries.items() if now >= exp]
        for tok in expired:
            self._entries.pop(tok, None)

    def mint(self, args: Dict[str, Any], root: Path) -> str:
        """Stage a deep copy of caller args (excluding mode/preflight_token) and mint pf_<16hex>."""
        now = self._clock()
        self._prune_expired(now)
        while len(self._entries) >= self._max_entries:
            self._entries.popitem(last=False)
        staged = {k: copy.deepcopy(v) for k, v in args.items() if k not in _STAGING_EXCLUDED_KEYS}
        tok = f"{TOKEN_PREFIX}{secrets.token_hex(8)}"
        while tok in self._entries:
            tok = f"{TOKEN_PREFIX}{secrets.token_hex(8)}"
        self._entries[tok] = (_workspace_key(root), now + self._ttl, staged)
        return tok

    def resolve(self, token: Any, root: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Resolve a valid, unexpired, workspace-matching token to a deep-copied args dict."""
        if not _is_valid_token_format(token):
            return None, "[PreflightToken] Invalid preflight_token format; expected 'pf_<16hex>'."
        now = self._clock()
        self._prune_expired(now)
        entry = self._entries.get(token)
        if entry is None:
            return None, "[PreflightToken] Unknown, expired, or already-consumed preflight_token; re-run mode='preflight'."
        ws_key, exp, staged = entry
        if now >= exp:
            self._entries.pop(token, None)
            return None, "[PreflightToken] Preflight token expired; re-run mode='preflight'."
        if ws_key != _workspace_key(root):
            return None, "[PreflightToken] Preflight token does not belong to this workspace."
        self._entries.move_to_end(token)
        return copy.deepcopy(staged), None

    def consume(self, token: Any, root: Path) -> bool:
        """Delete a workspace-matching token after successful disk persistence."""
        if not _is_valid_token_format(token):
            return False
        entry = self._entries.get(token)
        if entry is None:
            return False
        ws_key, _, _ = entry
        if ws_key != _workspace_key(root):
            return False
        self._entries.pop(token, None)
        return True

    def clear(self) -> None:
        """Remove all staged entries from memory."""
        self._entries.clear()

    def __len__(self) -> int:
        """Return current number of staged entries."""
        return len(self._entries)


_DEFAULT_CACHE = PreflightStagingCache()


def mint_preflight_token(
    args: Dict[str, Any],
    root: Path,
    cache: Optional[PreflightStagingCache] = None,
) -> str:
    """Mint a preflight token using the default or supplied cache."""
    target = cache if cache is not None else _DEFAULT_CACHE
    return target.mint(args, root)


def resolve_preflight_token(
    token: Any,
    root: Path,
    cache: Optional[PreflightStagingCache] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Resolve a preflight token using the default or supplied cache."""
    target = cache if cache is not None else _DEFAULT_CACHE
    return target.resolve(token, root)


def consume_preflight_token(
    token: Any,
    root: Path,
    cache: Optional[PreflightStagingCache] = None,
) -> bool:
    """Consume a preflight token using the default or supplied cache."""
    target = cache if cache is not None else _DEFAULT_CACHE
    return target.consume(token, root)


def prepare_record_args_with_token(
    args: Dict[str, Any],
    root: Path,
    cache: Optional[PreflightStagingCache] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]]:
    """Expand preflight_token and merge explicit overrides for mode='write'."""
    if "preflight_token" not in args or args.get("preflight_token") is None:
        return args, None, None
    mode = str(args.get("mode") or "write").strip().lower()
    if mode != "write":
        return None, None, f"[PreflightToken] preflight_token is only valid with mode='write' (got mode='{mode}')."
    token = args.get("preflight_token")
    staged, err = resolve_preflight_token(token, root, cache=cache)
    if err is not None or staged is None:
        return None, None, err or "[PreflightToken] Failed to resolve preflight_token."
    for key, val in args.items():
        if key in _STAGING_EXCLUDED_KEYS or val is None:
            continue
        staged[key] = copy.deepcopy(val)
    staged["mode"] = "write"
    return staged, str(token), None
