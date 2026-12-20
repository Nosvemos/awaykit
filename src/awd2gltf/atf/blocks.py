"""Decoders for the mobile block formats an ATF file can carry.

ATF stores the same picture up to four times, once for each family of graphics
hardware: DXT for desktops, PVRTC for PowerVR, ETC1 for older Android devices
and, from version 3 of the format, ETC2. The DXT decoders live in
:mod:`awd2gltf.atf.decoder`; the other three are here.

Every decoder works on whole arrays of blocks at once and returns texels in
reading order, so the caller can lay the blocks out with one reshape.
"""
from __future__ import annotations

import numpy as np

from ..errors import AtfError

# --- ETC1 and ETC2 -----------------------------------------------------------

#: brightness steps of the eight ETC1 tables, by the 2-bit number of a pixel
_ETC_STEPS = np.array([[2, 8, -2, -8], [5, 17, -5, -17], [9, 29, -9, -29],
                       [13, 42, -13, -42], [18, 60, -18, -60], [24, 80, -24, -80],
                       [33, 106, -33, -106], [47, 183, -47, -183]], np.int32)
#: colour distances of the ETC2 "T" and "H" modes
_ETC2_DISTANCES = np.array([3, 6, 11, 16, 23, 32, 41, 64], np.int32)
#: ETC2 alpha tables: sixteen sets of eight steps
_EAC_STEPS = np.array([
    [-3, -6, -9, -15, 2, 5, 8, 14], [-3, -7, -10, -13, 2, 6, 9, 12],
    [-2, -5, -8, -13, 1, 4, 7, 12], [-2, -4, -6, -13, 1, 3, 5, 12],
    [-3, -6, -8, -12, 2, 5, 7, 11], [-3, -7, -9, -11, 2, 6, 8, 10],
    [-4, -7, -8, -11, 3, 6, 7, 10], [-3, -5, -8, -11, 2, 4, 7, 10],
    [-2, -6, -8, -10, 1, 5, 7, 9], [-2, -5, -8, -10, 1, 4, 7, 9],
    [-2, -4, -8, -10, 1, 3, 7, 9], [-2, -5, -7, -10, 1, 4, 6, 9],
    [-3, -4, -7, -10, 2, 3, 6, 9], [-1, -2, -3, -10, 0, 1, 2, 9],
    [-4, -6, -8, -9, 3, 5, 7, 8], [-3, -5, -7, -9, 2, 4, 6, 8]], np.int32)

# ETC numbers the pixels of a block column by column; texels are returned row
# by row. For the texel at (x, y), _COLUMN_MAJOR gives the pixel's ETC number.
_X = np.arange(16) % 4
_Y = np.arange(16) // 4
_COLUMN_MAJOR = _X * 4 + _Y


def _words(blocks: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The two big-endian 32-bit halves of each 8-byte block, as int64."""
    b = blocks.astype(np.int64)
    high = b[:, 0] << 24 | b[:, 1] << 16 | b[:, 2] << 8 | b[:, 3]
    low = b[:, 4] << 24 | b[:, 5] << 16 | b[:, 6] << 8 | b[:, 7]
    return high, low


def _etc_selectors(low: np.ndarray) -> np.ndarray:
    """The 2-bit number of every texel: (N, 16), row by row."""
    bits = low[:, None] >> _COLUMN_MAJOR
    return ((bits >> 16 & 1) << 1 | (bits & 1)).astype(np.int64)


def _paint(colours: np.ndarray, selectors: np.ndarray) -> np.ndarray:
    """Pick one of four (N, 4, 3) colours for each of the (N, 16) texels."""
    return np.take_along_axis(np.clip(colours, 0, 255), selectors[..., None], axis=1)


def decode_etc(blocks: np.ndarray, etc2: bool = False) -> np.ndarray:
    """ETC1 or, with ``etc2``, ETC2 RGB blocks: (N, 8) bytes -> (N, 16, 3).

    ETC2 is ETC1 plus three modes that take the place of ETC1 blocks whose
    second colour would be out of range.
    """
    high, low = _words(blocks)
    selectors = _etc_selectors(low)
    rgb = blocks[:, :3].astype(np.int32)
    flags = blocks[:, 3].astype(np.int32)
    differential = (flags & 2) != 0
    flipped = (flags & 1) != 0

    base = rgb >> 3
    delta = rgb & 7
    second = base + delta - ((delta & 4) << 1)        # the 3 bits are signed
    inside = np.clip(second, 0, 31)
    first_colour = np.where(differential[:, None], base << 3 | base >> 2, (rgb >> 4) * 17)
    second_colour = np.where(differential[:, None], inside << 3 | inside >> 2,
                             (rgb & 15) * 17)

    # the block is cut in two halves, side by side or one above the other
    lower_half = np.where(flipped[:, None], _Y >= 2, _X >= 2)        # (N, 16)
    colour = np.where(lower_half[..., None], second_colour[:, None], first_colour[:, None])
    table = np.where(lower_half, (flags >> 2 & 7)[:, None], (flags >> 5)[:, None])
    out = np.clip(colour + _ETC_STEPS[table, selectors][..., None], 0, 255)
    if not etc2:
        return out.astype(np.uint8)

    overflow = differential[:, None] & (second != inside)            # (N, 3)
    t_mode = overflow[:, 0]
    h_mode = ~t_mode & overflow[:, 1]
    planar = ~t_mode & ~h_mode & overflow[:, 2]
    if t_mode.any():
        out[t_mode] = _etc2_t(high[t_mode], selectors[t_mode])
    if h_mode.any():
        out[h_mode] = _etc2_h(high[h_mode], selectors[h_mode])
    if planar.any():
        out[planar] = _etc2_planar(high[planar], low[planar])
    return out.astype(np.uint8)


def _etc2_t(high: np.ndarray, selectors: np.ndarray) -> np.ndarray:
    """Two colours and one distance: the second colour also comes lighter and darker."""
    one = np.stack([(high >> 27 & 3) << 2 | (high >> 24 & 3), high >> 20 & 15,
                    high >> 16 & 15], axis=1) * 17
    two = np.stack([high >> 12 & 15, high >> 8 & 15, high >> 4 & 15], axis=1) * 17
    step = _ETC2_DISTANCES[(high >> 2 & 3) << 1 | (high & 1)][:, None]
    return _paint(np.stack([one, two + step, two, two - step], axis=1), selectors)


def _etc2_h(high: np.ndarray, selectors: np.ndarray) -> np.ndarray:
    """Two colours and one distance: both colours come lighter and darker."""
    one = np.stack([high >> 27 & 15, (high >> 24 & 7) << 1 | (high >> 20 & 1),
                    (high >> 19 & 1) << 3 | (high >> 15 & 7)], axis=1) * 17
    two = np.stack([high >> 11 & 15, high >> 7 & 15, high >> 3 & 15], axis=1) * 17
    # the order of the two colours is the lowest bit of the distance's number
    order = (one[:, 0] << 16 | one[:, 1] << 8 | one[:, 2]) >= \
        (two[:, 0] << 16 | two[:, 1] << 8 | two[:, 2])
    step = _ETC2_DISTANCES[(high >> 2 & 1) << 2 | (high & 1) << 1 | order][:, None]
    return _paint(np.stack([one + step, one - step, two + step, two - step], axis=1),
                  selectors)


def _etc2_planar(high: np.ndarray, low: np.ndarray) -> np.ndarray:
    """Three corner colours with a smooth gradient between them."""
    def six(value):
        return value << 2 | value >> 4

    def seven(value):
        return value << 1 | value >> 6

    origin = np.stack([six(high >> 25 & 63),
                       seven((high >> 24 & 1) << 6 | (high >> 17 & 63)),
                       six((high >> 16 & 1) << 5 | (high >> 11 & 3) << 3 | (high >> 7 & 7))],
                      axis=1)
    right = np.stack([six((high >> 2 & 31) << 1 | (high & 1)), seven(low >> 25 & 127),
                      six(low >> 19 & 63)], axis=1)
    below = np.stack([six(low >> 13 & 63), seven(low >> 6 & 127), six(low & 63)], axis=1)
    x = _X[None, :, None]
    y = _Y[None, :, None]
    o = origin[:, None]
    return np.clip((x * (right[:, None] - o) + y * (below[:, None] - o) + 4 * o + 2) >> 2,
                   0, 255)


def decode_eac(blocks: np.ndarray) -> np.ndarray:
    """ETC2 alpha blocks: (N, 8) bytes -> (N, 16)."""
    b = blocks.astype(np.int64)
    bits = b[:, 2] << 40 | b[:, 3] << 32 | b[:, 4] << 24 | b[:, 5] << 16 | b[:, 6] << 8 | b[:, 7]
    selectors = bits[:, None] >> (45 - 3 * _COLUMN_MAJOR) & 7
    steps = _EAC_STEPS[(b[:, 1] & 15)[:, None], selectors]
    return np.clip(b[:, :1] + steps * (b[:, 1:2] >> 4), 0, 255).astype(np.uint8)


def join_etc1(flags: bytes, selectors: bytes, colours: np.ndarray, count: int) -> np.ndarray:
    """Put ETC1 blocks back together from the three parts ATF splits them into.

    ``flags`` holds the fourth byte of every block, ``selectors`` the last
    four, and ``colours`` is a picture of 5-bit values, one pixel for a block:
    its upper half holds every block's first colour and its lower half the
    second.
    """
    if len(flags) < count or len(selectors) < count * 4:
        raise AtfError(f"ETC1 data too short for {count} blocks")
    rows = colours.shape[0] // 2
    if rows * colours.shape[1] < count:
        raise AtfError(f"ETC1 colour image {colours.shape[1]}x{colours.shape[0]} too small "
                       f"for {count} blocks")
    first = colours[:rows].reshape(-1, 3)[:count].astype(np.int32)
    second = colours[rows:2 * rows].reshape(-1, 3)[:count].astype(np.int32)
    out = np.empty((count, 8), np.uint8)
    out[:, 3] = np.frombuffer(flags, np.uint8, count=count)
    out[:, 4:] = np.frombuffer(selectors, np.uint8, count=count * 4).reshape(count, 4)
    differential = (out[:, 3:4] & 2) != 0
    step = np.clip(second - first, -4, 3) & 7
    out[:, :3] = np.where(differential, first << 3 | step, (first >> 1) << 4 | second >> 1)
    return out


# --- PVRTC -------------------------------------------------------------------

def _morton(x: np.ndarray, y: np.ndarray, across: int, down: int) -> np.ndarray:
    """Where the block at (x, y) is stored: PVRTC keeps its blocks in Z order."""
    shared = min(across, down).bit_length() - 1
    index = np.zeros_like(x)
    for bit in range(shared):
        index |= (y >> bit & 1) << (2 * bit) | (x >> bit & 1) << (2 * bit + 1)
    longer = x if across > down else y
    return index | (longer >> shared) << (2 * shared)


def _pvrtc_colours(word: np.ndarray, first: bool) -> np.ndarray:
    """A block's 16-bit colour as 5-bit red, green, blue and 4-bit alpha."""
    opaque = (word & 0x8000) != 0
    if first:    # one bit less of blue: its lowest bit says how the block blends
        solid_blue = (word & 0x1E) | (word >> 4 & 1)
        clear_blue = (word >> 1 & 7) << 2 | (word >> 2 & 3)
    else:
        solid_blue = word & 0x1F
        clear_blue = (word & 0xF) << 1 | (word >> 3 & 1)
    solid = np.stack([word >> 10 & 0x1F, word >> 5 & 0x1F, solid_blue,
                      np.full_like(word, 15)], axis=-1)
    clear = np.stack([(word >> 8 & 0xF) << 1 | (word >> 11 & 1),
                      (word >> 4 & 0xF) << 1 | (word >> 7 & 1), clear_blue,
                      (word >> 12 & 7) << 1], axis=-1)
    return np.where(opaque[..., None], solid, clear).astype(np.int32)


def decode_pvrtc(data: bytes, width: int, height: int) -> np.ndarray:
    """A PVRTC picture with 4 bits a pixel: -> (height, width, 4) RGBA.

    Each 8-byte block covers 4x4 pixels and holds two colours and sixteen
    2-bit blend values. The two colours are not used block by block: they
    form two small pictures that are scaled up smoothly, and every pixel is a
    blend of the two at its place.
    """
    across, down = width // 4, height // 4
    if across < 2 or down < 2 or width & (width - 1) or height & (height - 1):
        raise AtfError(f"PVRTC needs a power-of-two size of at least 8x8, not {width}x{height}")
    if len(data) < across * down * 8:
        raise AtfError(f"PVRTC data too short ({len(data)} bytes, need {across * down * 8})")
    words = np.frombuffer(data, "<u4", count=across * down * 2).reshape(-1, 2).astype(np.int64)
    block_y, block_x = np.mgrid[0:down, 0:across]
    order = _morton(block_x, block_y, across, down)
    blend_bits = words[order, 0]
    colour_bits = words[order, 1]
    one = _pvrtc_colours(colour_bits & 0xFFFF, first=True)
    two = _pvrtc_colours(colour_bits >> 16, first=False)

    y, x = np.mgrid[0:height, 0:width]
    # a pixel lies between the centres of four blocks; the edges wrap around
    shifted_x, shifted_y = (x - 2) % width, (y - 2) % height
    left, across_step = shifted_x // 4, shifted_x % 4
    top, down_step = shifted_y // 4, shifted_y % 4
    right, bottom = (left + 1) % across, (top + 1) % down
    weights = [((4 - across_step) * (4 - down_step))[..., None],
               (across_step * (4 - down_step))[..., None],
               ((4 - across_step) * down_step)[..., None],
               (across_step * down_step)[..., None]]

    def scaled_up(colours: np.ndarray) -> np.ndarray:
        total = (colours[top, left] * weights[0] + colours[top, right] * weights[1]
                 + colours[bottom, left] * weights[2] + colours[bottom, right] * weights[3])
        total[..., :3] = (total[..., :3] >> 1) + (total[..., :3] >> 6)
        total[..., 3] += total[..., 3] >> 4
        return total

    value = (blend_bits[y // 4, x // 4] >> ((y % 4 * 4 + x % 4) * 2) & 3).astype(np.int64)
    punch_through = (colour_bits[y // 4, x // 4] & 1) != 0
    share = np.where(punch_through, np.array([0, 4, 4, 8])[value],
                     np.array([0, 3, 5, 8])[value])[..., None]
    out = (scaled_up(one) * (8 - share) + scaled_up(two) * share) >> 3
    out[..., 3][punch_through & (value == 2)] = 0
    return np.clip(out, 0, 255).astype(np.uint8)


def join_pvrtc(flags: bytes, blend: bytes, colours: np.ndarray, across: int,
               down: int, alpha: bool = True) -> bytes:
    """Put PVRTC blocks back together from the three parts ATF splits them into.

    ``flags`` holds three bits for every block (how it blends, and whether
    each of its two colours is opaque), ``blend`` the 32 blend bits, and
    ``colours`` is a picture of 5-bit values: the first colour of every block
    in its upper half and the second in its lower half, each at the block's
    own place. A texture without ``alpha`` keeps only the first of the three
    bits: its colours are all opaque.
    """
    count = across * down
    if len(flags) < count or len(blend) < count * 4:
        raise AtfError(f"PVRTC data too short for {count} blocks")
    if colours.shape[0] < 2 * down or colours.shape[1] < across:
        raise AtfError(f"PVRTC colour image {colours.shape[1]}x{colours.shape[0]} too small "
                       f"for {across}x{down} blocks")
    block_y, block_x = np.mgrid[0:down, 0:across]
    order = _morton(block_x, block_y, across, down).reshape(-1)
    packed = colours.astype(np.int64)
    packed = packed[..., 0] << 10 | packed[..., 1] << 5 | packed[..., 2]
    bits = np.frombuffer(flags, np.uint8, count=count).astype(np.int64)
    if not alpha:
        bits = bits & 1 | 6
    one = np.zeros(count, np.int64)
    two = np.zeros(count, np.int64)
    one[order] = packed[:down, :across].reshape(-1)
    two[order] = packed[down:2 * down, :across].reshape(-1)
    one = (one & 0x7FFE) | (bits & 1) | (bits >> 1 & 1) << 15
    two = (two & 0x7FFF) | (bits >> 2 & 1) << 15
    out = np.empty((count, 8), np.uint8)
    out[:, :4] = np.frombuffer(blend, np.uint8, count=count * 4).reshape(count, 4)
    out[:, 4] = one & 255
    out[:, 5] = one >> 8
    out[:, 6] = two & 255
    out[:, 7] = two >> 8
    return out.tobytes()
