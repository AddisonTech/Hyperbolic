"""What an object holds, all the way down: a hash of it, and whether two objects share anything that can change.

Used to prove that trying plans changes nothing (lane3_design.md, h): every number, array, tensor and name reachable
from the simulator or from lane 5's copies goes into the hash, private ones included.
"""

from __future__ import annotations

import hashlib
import random
import types
import weakref
from collections.abc import Mapping
from pathlib import Path

import numpy as np

PLAIN = (int, float, complex, str, bytes, bool, type(None), np.generic)
BY_NAME = (type, types.FunctionType, types.BuiltinFunctionType, types.MethodType, types.ModuleType, Path)



def parts(value):
    """What an object holds, as (label, thing) pairs. Unknown kinds are an error, so that nothing is skipped."""
    if isinstance(value, Mapping):
        return [(repr(k), v) for k, v in value.items()]
    if isinstance(value, (list, tuple)):
        return list(enumerate(value))
    if isinstance(value, (set, frozenset)):
        return list(enumerate(sorted(value, key=repr)))
    if isinstance(value, range):
        return [("range", repr(value))]
    if isinstance(value, weakref.ref):
        return [("to", value())]
    if isinstance(value, np.random.Generator):
        return [("state", value.bit_generator.state)]
    if isinstance(value, np.random.RandomState):
        return [("state", value.get_state())]
    held = dict(getattr(value, "__dict__", {}))
    for kind in type(value).__mro__:
        slots = kind.__dict__.get("__slots__", ())
        for name in (slots,) if isinstance(slots, str) else slots:
            if hasattr(value, name):
                held[name] = getattr(value, name)
    if not held and not hasattr(value, "__dict__"):
        if type(value).__module__.split(".")[0] in ("torch", "numpy"):  # a device or a data type
            return [("is", repr(value))]
        raise TypeError(f"no way to look inside a {type(value)}")
    return list(held.items())


def is_tensor(value) -> bool:
    return type(value).__module__.startswith("torch") and hasattr(value, "detach") and hasattr(value, "numpy")


def walk(*roots):
    """Every (path, object) reachable from the roots, each object once and in a fixed order."""
    seen, waiting = {}, [((i,), r) for i, r in reversed(list(enumerate(roots)))]
    while waiting:
        path, value = waiting.pop()
        if isinstance(value, PLAIN) or isinstance(value, BY_NAME):
            yield path, value, None
            continue
        if id(value) in seen:
            yield path, value, seen[id(value)][0]
            continue
        seen[id(value)] = len(seen), value  # holding it keeps its id from being used again
        yield path, value, None
        if not isinstance(value, np.ndarray) and not is_tensor(value):
            waiting.extend((path + (label,), v) for label, v in reversed(parts(value)))


def fingerprint(*roots) -> str:
    """A hash over every number, array, tensor and name reachable from the roots."""
    digest = hashlib.sha256()
    for path, value, before in walk(*roots):
        digest.update(f"{path[-1]}|{type(value).__qualname__}|".encode())
        if before is not None:
            digest.update(f"again {before}".encode())
        elif isinstance(value, np.ndarray) or is_tensor(value):
            array = value if isinstance(value, np.ndarray) else value.detach().numpy()
            digest.update(f"{array.dtype}{array.shape}".encode())
            digest.update(repr(array.tolist()).encode() if array.dtype.hasobject else array.tobytes())
        elif isinstance(value, BY_NAME):
            digest.update(str(getattr(value, "__qualname__", None) or getattr(value, "__name__", value)).encode())
        elif isinstance(value, PLAIN):
            digest.update(repr(value).encode())
    return digest.hexdigest()


def random_states() -> str:
    import torch

    return fingerprint(random.getstate(), np.random.get_state(), torch.get_rng_state())


def shared(one, other) -> list:
    """The places in `one` that hold an object or an array's memory that `other` can reach too."""
    def changeable(root):
        for path, value, before in walk(root):
            if before is None and not isinstance(value, PLAIN + BY_NAME + (tuple, range, frozenset)):
                yield path, value

    theirs = {id(v): v for _, v in changeable(other)}
    arrays = [v for v in theirs.values() if isinstance(v, np.ndarray)]
    tensors = {v.data_ptr() for v in theirs.values() if is_tensor(v) and v.numel()}
    return [path for path, v in changeable(one) if id(v) in theirs
            or isinstance(v, np.ndarray) and any(np.may_share_memory(v, a) for a in arrays)
            or is_tensor(v) and v.numel() and v.data_ptr() in tensors]
