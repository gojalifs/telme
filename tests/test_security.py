from app.security import detect_platform, validate_social_url

def test_supported_platforms():
    assert detect_platform("https://www.tiktok.com/@abc/video/123") == "TikTok"
    assert detect_platform("https://www.instagram.com/reel/abc/") == "Instagram"
    assert detect_platform("https://www.threads.net/@abc/post/123") == "Threads"
    assert detect_platform("https://x.com/abc/status/123") == "X / Twitter"
    assert detect_platform("https://twitter.com/abc/status/123") == "X / Twitter"

def test_rejects_lookalike_domains():
    assert not validate_social_url("https://tiktok.com.attacker.example/video/1")[0]
    assert not validate_social_url("https://instagram.com.evil.test/p/1")[0]
    assert not validate_social_url("http://www.tiktok.com/@abc/video/1")[0]
    assert not validate_social_url("https://127.0.0.1/private")[0]
    assert not validate_social_url("https://example.com/")[0]

def test_accepts_short_social_domains():
    assert validate_social_url("https://vm.tiktok.com/abc123/")[0]
    assert validate_social_url("https://instagr.am/p/abc123/")[0]
