from pathlib import Path

from spotdl.console.web import _set_default_music_output
from spotdl.utils.config import DOWNLOADER_OPTIONS, WEB_OPTIONS


def test_default_web_output_uses_music_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    downloader_settings = {**DOWNLOADER_OPTIONS}

    _set_default_music_output(downloader_settings)

    assert downloader_settings["output"] == str(
        tmp_path / "Music" / DOWNLOADER_OPTIONS["output"]
    )
    assert WEB_OPTIONS["web_use_output_dir"] is True


def test_custom_web_output_is_preserved():
    downloader_settings = {**DOWNLOADER_OPTIONS, "output": "custom/{title}.mp3"}

    _set_default_music_output(downloader_settings)

    assert downloader_settings["output"] == "custom/{title}.mp3"
