"""New attachments must never replace an existing saved image."""
from __future__ import annotations

from freehand import export

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32


def test_saving_after_an_image_was_removed_keeps_every_remaining_attachment(tmp_path):
    first = export.store_image(tmp_path, PNG + b"first")
    second = export.store_image(tmp_path, PNG + b"second")
    third = export.store_image(tmp_path, PNG + b"third")
    second.unlink()
    newest = export.store_image(tmp_path, PNG + b"newest")
    assert first.read_bytes() == PNG + b"first"
    assert third.read_bytes() == PNG + b"third"
    assert newest.read_bytes() == PNG + b"newest"
    assert newest.name == "0004.png"


def test_numbering_continues_across_image_formats(tmp_path):
    folder = tmp_path / "images"
    folder.mkdir()
    (folder / "0007.jpg").write_bytes(b"saved jpeg")
    (folder / "notes.txt").write_text("ignore me")
    image = export.store_image(tmp_path, PNG)
    assert image.name == "0008.png"
    assert (folder / "0007.jpg").read_bytes() == b"saved jpeg"
