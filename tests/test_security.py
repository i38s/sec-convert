import pytest

from secconvert.errors import UserError
from secconvert.security import sanitize_filename, unique_path, validate_url


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/x", "http://localhost/x", "http://169.254.169.254/latest/meta-data",
    "http://10.0.0.5/a", "http://192.168.1.1/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
    "file:///etc/passwd", "ftp://example.com/a", "javascript:alert(1)",
    "https://user:pw@example.com/", "http://example.com:22/", "", "not a url",
])
def test_blocked_urls(url):
    with pytest.raises(UserError):
        validate_url(url)


def test_sanitize():
    assert "/" not in sanitize_filename("../../etc/passwd")
    assert sanitize_filename("a<b>:c|d?.mp4") == "a_b__c_d_.mp4"
    assert sanitize_filename("con.txt").startswith("_")
    assert sanitize_filename("...") == "file"
    assert len(sanitize_filename("x" * 500 + ".mp4")) < 140


def test_unique_path_stays_inside(tmp_path):
    p = unique_path(tmp_path, "../../evil.txt")
    assert p.parent == tmp_path.resolve() or p.parent == tmp_path
    p.write_text("x")
    assert unique_path(tmp_path, "../../evil.txt") != p
