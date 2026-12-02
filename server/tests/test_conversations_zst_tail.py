"""Reading of a `.jsonl.zst` rollout (spec §6.3; plan PR 3 §2.3): frames, bounds, errors and
resumes. Streams are invented and compressed at runtime under `tmp_path`."""

import os
import struct

import pytest
import zstandard
from codex_sessions_support import compress

from nexus.conversations import jsonl_tail, zst_tail
from nexus.conversations.zst_tail import read_zst


def lines_of(n: int, width: int = 20) -> bytes:
    return b"".join(f"{i:0{width}d}".encode() + b"\n" for i in range(n))


def read(tmp_path, data: bytes, *, start=0, budget=1 << 30, skipping=False, end=None):
    path = tmp_path / "r.jsonl.zst"
    path.write_bytes(data)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    try:
        return read_zst(fd, compressed_end=len(data) if end is None else end, start=start,
                        budget=budget, skipping=skipping)
    finally:
        os.close(fd)


def texts(got) -> list[bytes]:
    return [line.data for line in got.tail.lines]


def skippable(payload: bytes = b"x" * 16) -> bytes:
    return struct.pack("<II", 0x184D2A50, len(payload)) + payload


def test_every_frame_is_read_skippable_frames_included(tmp_path):
    data = lines_of(300)
    third = len(data) // 3
    stream = (compress(data[:third]) + skippable() + compress(data[third:2 * third])
              + compress(data[2 * third:]))
    single = zstandard.ZstdDecompressor().decompressobj().decompress(stream)
    assert len(single) < len(data)  # precondition: one decompressobj stops at the first frame

    got = read(tmp_path, stream)

    assert b"".join(t + b"\n" for t in texts(got)) == data
    assert got.tail.at_end and not got.error and not got.too_large


def test_a_bomb_stops_at_the_cap_within_bounded_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(zst_tail, "CAP", 4 << 20)
    packer = zstandard.ZstdCompressor(level=3).compressobj()
    zeros = b"\0" * (1 << 20)
    bomb = b"".join(packer.compress(zeros) for _ in range(300)) + packer.flush()
    assert len(bomb) < 64 << 10  # precondition: 300 MiB of zeros fit in a few KiB

    got = read(tmp_path, bomb, budget=2 << 20)
    assert not got.too_large and not got.tail.at_end and got.tail.skipping
    total = got.tail.read
    while not got.too_large:
        got = read(tmp_path, bomb, start=got.tail.offset, budget=2 << 20, skipping=True)
        total += got.tail.read
        assert got.tail.peak <= jsonl_tail.LINE_MAX + jsonl_tail.CHUNK

    assert total == 4 << 20 and not got.tail.at_end and not got.error


@pytest.mark.parametrize(("extra", "too_large"), [(0, False), (1, True)])
def test_a_stream_of_exactly_the_cap_ends_ok(tmp_path, monkeypatch, extra, too_large):
    data = lines_of(100)
    monkeypatch.setattr(zst_tail, "CAP", len(data))

    got = read(tmp_path, compress(data + b"x" * extra))

    assert got.too_large is too_large and got.tail.at_end is not too_large
    assert len(got.tail.lines) == 100


def test_a_truncated_stream_ends_silently_without_its_last_partial_line(tmp_path):
    data = lines_of(100_000)  # several zstd blocks of 128 KiB
    stream = compress(data, level=1)
    cut = stream[: len(stream) // 2]

    got = read(tmp_path, cut)

    assert not got.error and got.tail.at_end
    kept = b"".join(t + b"\n" for t in texts(got))
    assert data.startswith(kept) and 0 < len(kept) < len(data)
    assert got.tail.offset == len(kept)


def test_invalid_bytes_after_a_frame_keep_the_lines_already_read(tmp_path):
    data = lines_of(40000)  # several chunks of 64 KiB
    garbage = b"not zstd" * 10
    with pytest.raises(zstandard.ZstdError):  # precondition: these bytes are refused
        zstandard.ZstdDecompressor().decompressobj().decompress(garbage)

    got = read(tmp_path, compress(data) + garbage)

    assert got.error and not got.tail.at_end
    kept = b"".join(t + b"\n" for t in texts(got))
    assert kept and data.startswith(kept)


def test_a_frame_that_declares_a_window_too_large_is_refused(tmp_path):
    params = zstandard.ZstdCompressionParameters.from_level(19, window_log=26)
    packer = zstandard.ZstdCompressor(compression_params=params).compressobj()
    stream = packer.compress(lines_of(10)) + packer.flush()  # no content size: 64 MiB window

    got = read(tmp_path, stream)

    assert got.error and not got.tail.lines and not got.tail.at_end


def test_a_resume_drops_the_bytes_before_start_off_the_budget_and_keeps_line_zero(tmp_path):
    data = lines_of(1000)
    start = 21 * 600

    got = read(tmp_path, compress(data), start=start, budget=21 * 10)

    assert got.head_line == b"0" * 20
    assert got.tail.read == 21 * 10 and len(got.tail.lines) == 10
    assert got.tail.lines[0].start == start and got.tail.lines[0].data == f"{600:020d}".encode()


def test_a_resume_counts_the_dropped_bytes_against_the_cap(tmp_path, monkeypatch):
    data = lines_of(1000)
    monkeypatch.setattr(zst_tail, "CAP", 21 * 700)

    got = read(tmp_path, compress(data), start=21 * 600)

    assert got.too_large and len(got.tail.lines) == 100


def test_a_long_line_is_skipped_across_two_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(jsonl_tail, "LINE_MAX", 1 << 10)
    data = b"a" * (9 << 10) + b"\n" + b"after\n"
    stream = compress(data)

    first = read(tmp_path, stream, budget=4 << 10)
    assert first.tail.skipping and not first.tail.lines and first.tail.oversized == 1
    second = read(tmp_path, stream, start=first.tail.offset, budget=8 << 10, skipping=True)

    assert texts(second) == [b"after"] and second.tail.oversized == 0
    assert second.head_line is None  # line 0 is too long to be a head


def test_compressed_bytes_past_the_lstat_size_are_not_read(tmp_path):
    first, second = compress(lines_of(10)), compress(b"zqappended\n")

    got = read(tmp_path, first + second, end=len(first))

    assert len(got.tail.lines) == 10 and got.tail.at_end


def test_an_empty_file_is_an_empty_stream(tmp_path):
    got = read(tmp_path, b"")

    assert not got.tail.lines and got.tail.at_end and not got.error


def test_a_resume_past_the_end_of_the_stream_reads_nothing(tmp_path):
    got = read(tmp_path, compress(lines_of(3)), start=10_000)

    assert not got.tail.lines and got.tail.at_end and got.tail.offset == 10_000
