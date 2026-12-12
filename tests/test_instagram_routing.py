from unittest.mock import patch
from app import extractor

POST_URL = "https://www.instagram.com/p/DgtI_aHiMW5/?utm_source=ig_web_copy_link"
REEL_URL = "https://www.instagram.com/reel/Dg1CCy0Pu-P/?utm_source=ig_web_copy_link"

def test_post_inspect_goes_directly_to_gallery_dl():
    expected = {"platform": "Instagram", "title": "post", "is_video": False, "is_album": True, "qualities": [], "item_count": 3}
    with patch.object(extractor, "validate_social_url", return_value=(True, "Instagram", "www.instagram.com")), \
         patch.object(extractor, "_inspect_with_gallery_dl", return_value=expected) as gallery, \
         patch.object(extractor, "_inspect_with_ytdlp") as ytdlp:
        assert extractor.inspect_url(POST_URL) == expected
        gallery.assert_called_once_with(POST_URL, "Instagram")
        ytdlp.assert_not_called()

def test_reel_inspect_tries_ytdlp_first():
    expected = {"platform": "Instagram", "title": "reel", "is_video": True, "is_album": False, "qualities": [720], "item_count": 1}
    with patch.object(extractor, "validate_social_url", return_value=(True, "Instagram", "www.instagram.com")), \
         patch.object(extractor, "_inspect_with_ytdlp", return_value=expected) as ytdlp, \
         patch.object(extractor, "_inspect_with_gallery_dl") as gallery:
        assert extractor.inspect_url(REEL_URL) == expected
        ytdlp.assert_called_once_with(REEL_URL, "Instagram")
        gallery.assert_not_called()

def test_reel_inspect_falls_back_to_gallery_dl_if_ytdlp_fails():
    expected = {"platform": "Instagram", "title": "reel", "is_video": True, "is_album": False, "qualities": [], "item_count": 1}
    with patch.object(extractor, "validate_social_url", return_value=(True, "Instagram", "www.instagram.com")), \
         patch.object(extractor, "_inspect_with_ytdlp", side_effect=RuntimeError("no formats")), \
         patch.object(extractor, "_inspect_with_gallery_dl", return_value=expected) as gallery:
        assert extractor.inspect_url(REEL_URL) == expected
        gallery.assert_called_once_with(REEL_URL, "Instagram")

def test_post_download_goes_directly_to_gallery_dl(tmp_path):
    with patch.object(extractor, "validate_social_url", return_value=(True, "Instagram", "www.instagram.com")), \
         patch.object(extractor, "_download_with_gallery_dl", return_value=[tmp_path / "001.jpg"]) as gallery, \
         patch.object(extractor, "_download_with_ytdlp") as ytdlp:
        assert extractor.download_url(POST_URL, tmp_path, None) == [tmp_path / "001.jpg"]
        gallery.assert_called_once_with(POST_URL, tmp_path)
        ytdlp.assert_not_called()

def test_reel_download_tries_ytdlp_first(tmp_path):
    with patch.object(extractor, "validate_social_url", return_value=(True, "Instagram", "www.instagram.com")), \
         patch.object(extractor, "_download_with_ytdlp", return_value=[tmp_path / "001.mp4"]) as ytdlp, \
         patch.object(extractor, "_download_with_gallery_dl") as gallery:
        assert extractor.download_url(REEL_URL, tmp_path, None) == [tmp_path / "001.mp4"]
        ytdlp.assert_called_once_with(REEL_URL, tmp_path, None)
        gallery.assert_not_called()
