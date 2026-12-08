from freebox_dns_control.services.matcher import ServiceMatcher


def test_service_matcher_exact():
    matcher = ServiceMatcher(
        {"youtube": {"label": "YouTube", "icon": "▶️", "domains": ["youtube.com"]}}
    )
    assert matcher.match("youtube.com") == "youtube"
    assert matcher.match("YOUTUBE.COM") == "youtube"
    assert matcher.match("www.youtube.com") == "youtube"
    assert matcher.match("google.com") is None


def test_service_matcher_subdomain():
    matcher = ServiceMatcher(
        {
            "tiktok": {
                "label": "TikTok",
                "icon": "🎵",
                "domains": ["tiktok.com", "tiktokv.com"],
            }
        }
    )
    assert matcher.match("api.tiktok.com") == "tiktok"
    assert matcher.match("tiktokv.com") == "tiktok"
    assert matcher.match("not-tiktok.com") is None


def test_list_services():
    matcher = ServiceMatcher(
        {"youtube": {"label": "YouTube", "icon": "▶️", "domains": ["youtube.com"]}}
    )
    services = matcher.list_services()
    assert services == [{"key": "youtube", "label": "YouTube", "icon": "▶️"}]
