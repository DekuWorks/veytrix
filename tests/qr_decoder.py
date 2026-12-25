"""A small QR reader for tests. It is separate from the library that draws the code.

It reads the text the script prints, not the library's matrix, so a fault in the
drawing fails too. It covers versions 1 to 5 at error level L, which keep their data
in one block. It does not correct errors: every module must be right.
"""

from __future__ import annotations

import re

_CELL = re.compile("\\x1b\\[38;5;(\\d+);48;5;(\\d+)m\u2580")
DATA_CODEWORDS = {1: 19, 2: 34, 3: 55, 4: 80, 5: 108}
_MASKS = (
    lambda r, c: (r + c) % 2 == 0,
    lambda r, c: r % 2 == 0,
    lambda r, c: c % 3 == 0,
    lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0,
    lambda r, c: (r * c) % 2 + (r * c) % 3 == 0,
    lambda r, c: ((r * c) % 2 + (r * c) % 3) % 2 == 0,
    lambda r, c: ((r + c) % 2 + (r * c) % 3) % 2 == 0,
)


def modules_on_screen(text: str) -> list[list[bool]]:
    """Turn half-block text back into modules and strip the quiet zone."""

    rows: list[list[bool]] = []
    for line in text.splitlines():
        cells = _CELL.findall(line)
        if cells:
            rows.append([upper == "16" for upper, _lower in cells])
            rows.append([lower == "16" for _upper, lower in cells])
    dark = [(r, c) for r, row in enumerate(rows) for c, cell in enumerate(row) if cell]
    top, left = min(r for r, _c in dark), min(c for _r, c in dark)
    bottom, right = max(r for r, _c in dark), max(c for _r, c in dark)
    assert top >= 2 and left >= 2 and right <= len(rows[0]) - 3, "The quiet zone is too small."
    return [row[left : right + 1] for row in rows[top : bottom + 1]]


def _reserved(size: int, version: int) -> set[tuple[int, int]]:
    cells = {(6, i) for i in range(size)} | {(i, 6) for i in range(size)}
    cells |= {(r, c) for r in range(9) for c in range(9)}
    cells |= {(r, c) for r in range(9) for c in range(size - 8, size)}
    cells |= {(r, c) for r in range(size - 8, size) for c in range(9)}
    if version > 1:
        centre = size - 7
        cells |= {(centre + r, centre + c) for r in range(-2, 3) for c in range(-2, 3)}
    return cells


def decode(modules: list[list[bool]]) -> str:
    size = len(modules)
    assert all(len(row) == size for row in modules)
    version = (size - 17) // 4
    assert version in DATA_CODEWORDS and size == 17 + 4 * version

    form = 0
    for column in (0, 1, 2, 3, 4):
        form = form << 1 | modules[8][column]
    form ^= 0b10101
    assert form >> 3 == 0b01, "Not error level L."
    mask = _MASKS[form & 0b111]

    reserved = _reserved(size, version)
    bits: list[int] = []
    upwards = True
    right = size - 1
    while right > 0:
        if right == 6:
            right -= 1
        for step in range(size):
            row = size - 1 - step if upwards else step
            for column in (right, right - 1):
                if (row, column) not in reserved:
                    bits.append(modules[row][column] ^ mask(row, column))
        upwards = not upwards
        right -= 2

    stream = "".join(str(int(bit)) for bit in bits[: DATA_CODEWORDS[version] * 8])
    assert stream[:4] == "0100", "Not byte mode."
    length = int(stream[4:12], 2)
    data = stream[12 : 12 + length * 8]
    return bytes(int(data[i : i + 8], 2) for i in range(0, len(data), 8)).decode("utf-8")
