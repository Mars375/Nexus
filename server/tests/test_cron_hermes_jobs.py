"""Reading `jobs.json` (Phase 4, PR A3a, plan C3, C9, C12): the whitelist, the cap, strict
decoding, fixed codes, confinement, and nothing sensitive held, logged or answered."""

from __future__ import annotations

import json
import logging
import os
from datetime import timedelta

import pytest
from conversations_support import symlink_or_skip
from cron_hermes_support import NOW, cron_dir, fake_secret, job, write_jobs, write_raw

from nexus.cron_hermes import files, jobs_reader
from nexus.cron_hermes.jobs_reader import JobsFailed, read_jobs


def _read(folder):
    return read_jobs(folder, NOW)


def test_secrets_outside_the_whitelist_never_leave_the_decoder(tmp_path, caplog):
    folder = cron_dir(tmp_path)
    secret = fake_secret()
    seeded = job(prompt=f"utilise {secret}", script=secret, deliver=f"telegram:{secret}",
                 origin={"chat_id": secret, "name": "x"},
                 last_failure={"at": "2026-12-18T08:00:00+01:00", "detail": secret},
                 api_key=secret, skills=[secret], model={"name": secret})
    write_jobs(folder, [seeded, job(2, name=f"Nom {secret}", last_error=f"échec {secret}")])

    with caplog.at_level(logging.DEBUG):
        result = _read(folder)

    text = json.dumps(result.items, ensure_ascii=False)
    assert secret not in text and secret not in caplog.text
    assert [i["name"] for i in result.items][1].startswith("Nom ")
    assert "[REDACTED]" in result.items[1]["name"]
    assert "[REDACTED]" in result.items[1]["last_error"]


def test_the_hook_keeps_only_whitelisted_keys_of_the_expected_type(tmp_path, monkeypatch):
    folder = cron_dir(tmp_path)
    secret = fake_secret()
    write_jobs(folder, [job(name=[secret], last_error={"detail": secret},
                            schedule_display={"x": secret}, next_run_at=[secret],
                            paused_at=secret)])
    held: list = []
    real = jobs_reader.keep_whitelisted

    def spy(pairs):
        kept = real(pairs)
        held.append(kept)
        return kept

    monkeypatch.setattr(jobs_reader, "keep_whitelisted", spy)
    result = _read(folder)

    assert held, "the decoder did not use the whitelist hook"
    for kept in held:
        assert "prompt" not in kept and "origin" not in kept and "api_key" not in kept
        assert secret not in repr(kept)
    item = result.items[0]
    assert item["name"] is None and item["last_error"] is None and item["next_run_at"] is None
    assert secret not in json.dumps(result.items)


def test_paused_and_timezone_are_not_read(tmp_path):
    folder = cron_dir(tmp_path)
    write_jobs(folder, [job(paused=True, timezone="Europe/Paris")])
    result = _read(folder)
    assert result.items[0]["state"] == "scheduled"
    assert "paused" not in jobs_reader.WHITELIST and "timezone" not in jobs_reader.WHITELIST


def test_a_file_over_four_mebibytes_is_not_decoded(tmp_path, monkeypatch):
    folder = cron_dir(tmp_path)
    write_raw(folder, b" " * (4 * 1024 * 1024 + 1))
    monkeypatch.setattr(json, "loads", lambda *a, **k: pytest.fail("decoded"))
    with pytest.raises(JobsFailed) as caught:
        _read(folder)
    assert caught.value.code == "jobs_too_large"


def test_exactly_four_mebibytes_is_read(tmp_path):
    folder = cron_dir(tmp_path)
    body = json.dumps({"jobs": [job()]}).encode()
    write_raw(folder, body + b" " * (4 * 1024 * 1024 - len(body)))
    assert len(_read(folder).items) == 1


def _invalid_documents() -> list[bytes]:
    valid = json.dumps({"jobs": [job()]}).encode()
    return [
        valid[:-7],  # truncated
        valid.replace(b"Job 1", b"Job \xff\xfe"),  # invalid UTF-8
        b"\xef\xbb\xbf" + valid,  # BOM
        json.dumps({"jobs": [job(failure_streak=float("nan"))]}).encode(),  # NaN
        b'{"jobs": [], "x": ' + b"9" * 5000 + b"}",  # 5 000 digits
        b"[" * 100_000 + b"]" * 100_000,  # deep nesting
        b"[]", b'{"jobs": {}}', b'{"updated_at": "x"}', b'"jobs"', b"",
    ]


@pytest.mark.parametrize("index", range(11))
def test_an_invalid_document_is_jobs_invalid_without_its_text(tmp_path, caplog, index):
    folder = cron_dir(tmp_path)
    secret = fake_secret()
    data = _invalid_documents()[index].replace(b"Job 1", secret.encode())
    write_raw(folder, data)

    with caplog.at_level(logging.DEBUG), pytest.raises(JobsFailed) as caught:
        _read(folder)

    assert caught.value.code == "jobs_invalid"
    assert caught.value.__context__ is None and caught.value.__cause__ is None
    assert secret not in caplog.text and secret not in repr(caught.value)


def test_an_invalid_first_read_is_read_once_more(tmp_path, monkeypatch):
    folder = cron_dir(tmp_path)
    write_raw(folder, b'{"jobs": [')
    reads = []

    def repaired():
        reads.append(1)
        write_jobs(folder)

    monkeypatch.setattr(jobs_reader, "between_reads", repaired)
    assert len(_read(folder).items) == 1 and reads == [1]


def test_twice_invalid_is_jobs_invalid(tmp_path, monkeypatch):
    folder = cron_dir(tmp_path)
    write_raw(folder, b'{"jobs": [')
    reads = []
    monkeypatch.setattr(jobs_reader, "between_reads", lambda: reads.append(1))
    with pytest.raises(JobsFailed) as caught:
        _read(folder)
    assert caught.value.code == "jobs_invalid" and reads == [1]


def test_a_missing_file_is_jobs_missing(tmp_path):
    with pytest.raises(JobsFailed) as caught:
        _read(cron_dir(tmp_path))
    assert caught.value.code == "jobs_missing"


def test_a_symlinked_file_is_refused_before_any_read(tmp_path, monkeypatch):
    folder = cron_dir(tmp_path)
    target = write_jobs(cron_dir(tmp_path / "ailleurs"))
    symlink_or_skip(folder / "jobs.json", target, directory=False)
    monkeypatch.setattr(os, "open", lambda *a, **k: pytest.fail("opened"))
    with pytest.raises(JobsFailed) as caught:
        _read(folder)
    assert caught.value.code == "jobs_refused"


def test_a_hard_linked_file_is_refused(tmp_path, monkeypatch):
    folder = cron_dir(tmp_path)
    target = write_jobs(tmp_path)
    os.link(target, folder / "jobs.json")
    assert os.lstat(folder / "jobs.json").st_nlink == 2
    monkeypatch.setattr(os, "open", lambda *a, **k: pytest.fail("opened"))
    with pytest.raises(JobsFailed) as caught:
        _read(folder)
    assert caught.value.code == "jobs_refused"


def test_a_folder_named_jobs_json_is_refused(tmp_path):
    folder = cron_dir(tmp_path)
    (folder / "jobs.json").mkdir()
    with pytest.raises(JobsFailed) as caught:
        _read(folder)
    assert caught.value.code == "jobs_refused"


def test_a_file_swapped_between_lstat_and_open_is_refused(tmp_path, monkeypatch):
    folder = cron_dir(tmp_path)
    write_jobs(folder)

    def swap(path):
        path.rename(path.with_name("jobs.json.old"))  # keep the old inode alive: no number reuse
        write_jobs(folder, [job(), job(2)])

    monkeypatch.setattr(files, "after_lstat", swap)
    with pytest.raises(JobsFailed) as caught:
        _read(folder)
    assert caught.value.code == "jobs_refused"


def test_a_job_that_is_not_an_object_is_skipped(tmp_path):
    folder = cron_dir(tmp_path)
    write_jobs(folder, [job(), "texte", 3, None, [job(2)]])
    result = _read(folder)
    assert [i["ref"] for i in result.items] == [f"hermes-cron:{1:012x}"]
    assert result.skipped == 4


@pytest.mark.parametrize("bad", ["ABCDEF012345", "0123456789abc", "01234567890", 12, None,
                                 "SECRET"])
def test_an_id_outside_twelve_lowercase_hex_is_skipped(tmp_path, bad):
    folder = cron_dir(tmp_path)
    bad = fake_secret() if bad == "SECRET" else bad
    write_jobs(folder, [job(id=bad), job(2)])
    result = _read(folder)
    assert [i["ref"] for i in result.items] == [f"hermes-cron:{2:012x}"]
    assert result.skipped == 1
    assert fake_secret() not in json.dumps(result.items)


def test_a_duplicate_id_keeps_the_first(tmp_path):
    folder = cron_dir(tmp_path)
    write_jobs(folder, [job(name="premier"), job(name="second")])
    result = _read(folder)
    assert [i["name"] for i in result.items] == ["premier"] and result.skipped == 1


def test_names_and_errors_are_masked_then_cut(tmp_path):
    folder = cron_dir(tmp_path)
    write_jobs(folder, [job(name="n" * 119 + fake_secret(), last_error="e" * 400,
                            schedule_display="d" * 200)])
    item = _read(folder).items[0]
    assert len(item["name"]) <= 120 and fake_secret()[:4] not in item["name"]
    assert item["last_error"] == "e" * 300
    assert item["schedule"]["display"] == "d" * 120


def test_the_read_instant_is_the_one_given(tmp_path):
    folder = cron_dir(tmp_path)
    write_jobs(folder, [job(next_run_at=(NOW - timedelta(hours=1)).isoformat())])
    assert _read(folder).items[0]["late"] is True


def test_a_lone_surrogate_is_replaced_before_the_answer(tmp_path):
    """`json` decodes `\\ud800` into a lone surrogate, which UTF-8 cannot encode (PR 267)."""
    folder = cron_dir(tmp_path)
    document = json.dumps({"jobs": [job(name="Nom \ud800", last_error="x\udfff",
                                        state="\ud800", schedule_display="d\ud800",
                                        last_status="\udc00")]})
    write_raw(folder, document.encode("ascii"))
    [item] = _read(folder).items
    for value in (item["name"], item["last_error"], item["state_raw"],
                  item["schedule"]["display"], item["last_status_raw"]):
        value.encode("utf-8")  # strict: raises on a surrogate
        assert "\ufffd" in value
    assert item["name"] == "Nom \ufffd"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFO : POSIX seulement")
def test_a_fifo_swapped_in_before_the_open_does_not_block(tmp_path, monkeypatch):
    import threading

    folder = cron_dir(tmp_path)
    write_jobs(folder)

    def swap(path):
        path.unlink()
        os.mkfifo(path)

    monkeypatch.setattr(files, "after_lstat", swap)
    outcome: list = []

    def run():
        try:
            _read(folder)
        except JobsFailed as exc:
            outcome.append(exc.code)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(5)
    if worker.is_alive():  # unblock the open, so that the thread ends
        os.close(os.open(folder / "jobs.json", os.O_WRONLY | os.O_NONBLOCK))
        pytest.fail("open blocked on a FIFO")
    assert outcome == ["jobs_refused"]
