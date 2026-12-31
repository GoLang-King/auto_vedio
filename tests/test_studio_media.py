import subprocess

import pytest

from storyvision.v16.media_service import encode_preview, history_bin, validate_site


def test_restore_and_scope(tmp_path):
    source = tmp_path / 'video.mp4'
    source.write_bytes(b'original')
    assert history_bin(tmp_path, "episodes", ["b","a","b"])["ids"] == ["a","b"]
    assert history_bin(tmp_path, "materials")["ids"] == []
    assert history_bin(tmp_path, "episodes", ["a"], True)["ids"] == ["b"]
    assert source.read_bytes() == b'original'


def test_preview_hosts():
    validate_site("https://v.douyin.com/abc/", "douyin")
    validate_site("https://youtu.be/abc", "youtube")
    for url in ["https://youtube.com.fake.test", "file:///tmp/a", "http://localhost/test", "https://www.bilibili.com/"]:
        with pytest.raises(ValueError):
            validate_site(url, "youtube")


def test_real_preview(tmp_path):
    src, dst = tmp_path / 'in.mkv', tmp_path / 'out.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=160x100:duration=1',
                    '-c:v','ffv1', str(src)], check=True)
    encode_preview(src, dst)
    assert dst.read_bytes().index(b'moov') < dst.read_bytes().index(b'mdat')
