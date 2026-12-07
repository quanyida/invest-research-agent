from packages.source_meta.source_registry import (
    SOURCE_DOMAINS,
    WEBSITE_NAMES,
    apply_source_naming,
    resolve_website,
)


def test_source_domains_are_display_only_categories():
    assert set(SOURCE_DOMAINS) == {"structured", "search", "external", "other"}
    assert SOURCE_DOMAINS["structured"].label == "结构化数据"
    assert SOURCE_DOMAINS["search"].label == "网页搜索"
    assert SOURCE_DOMAINS["external"].label == "MCP 工具"


def test_website_mapping_covers_required_outlets():
    required = {
        "sina.com.cn",
        "eastmoney.com",
        "stcn.com",
        "cls.cn",
        "nbd.com.cn",
        "hexun.com",
        "sohu.com",
        "baijiahao.baidu.com",
        "toutiao.com",
        "eeo.com.cn",
        "stdaily.com",
        "baike.baidu.com",
        "163.com",
        "qq.com",
        "yicai.com",
        "jiemian.com",
        "thepaper.cn",
        "21jingji.com",
        "cs.com.cn",
        "cnstock.com",
    }
    assert required <= set(WEBSITE_NAMES)


def test_subdomains_map_to_same_site():
    assert resolve_website("https://finance.sina.com.cn/a") == ("sina.com.cn", "新浪财经")
    assert resolve_website("https://sina.com.cn/b") == ("sina.com.cn", "新浪财经")
    assert resolve_website("https://www.eastmoney.com/a") == ("eastmoney.com", "东方财富")


def test_specific_subdomain_wins_over_parent_domain():
    assert resolve_website("https://baijiahao.baidu.com/a")[1] == "百家号"
    assert resolve_website("https://baike.baidu.com/item/x")[1] == "百度百科"


def test_unknown_domain_falls_back_to_readable_name():
    assert resolve_website("https://finance.example.com/a") == ("example.com", "Example")
    assert resolve_website("https://news.example.co.uk/a") == ("example.co.uk", "Example")


def test_unknown_domains_render_readable_names():
    cases = {
        "https://www.facebook.com/x": ("facebook.com", "Facebook"),
        "https://www.reuters.com/x": ("reuters.com", "Reuters"),
        "https://www.bloomberg.com/x": ("bloomberg.com", "Bloomberg"),
        "https://example.com.cn/x": ("example.com.cn", "Example"),
        "https://foo-bar.com/x": ("foo-bar.com", "Foo bar"),
    }
    for url, expected in cases.items():
        assert resolve_website(url) == expected, url


def test_ip_host_falls_back_to_web_label():
    assert resolve_website("http://10.0.0.8:8080/a")[1] == "网页"


def test_publisher_domain_is_used_when_url_is_missing():
    assert resolve_website(None, "finance.sina.com.cn") == ("sina.com.cn", "新浪财经")


def test_readable_publisher_is_kept_as_is():
    assert resolve_website(None, "某财经媒体") == ("某财经媒体", "某财经媒体")


def test_missing_web_metadata_falls_back_to_web_label():
    assert resolve_website(None, None) == ("", "网页")


def test_apply_source_naming_uses_explicit_source_kind():
    payload = apply_source_naming(
        {
            "channel": "ifind",
            "tool": "ifind.stock_financials",
            "source_kind": "financial_report",
            "source_kind_label": "财报",
            "source_id": "ifind:financials",
        }
    )

    assert payload["source_kind"] == "financial_report"
    assert payload["source_kind_label"] == "财报"
    assert payload["source_name"] == "财报"
    assert payload["source_key"] == "ifind:ifind:financials"


def test_apply_source_naming_does_not_infer_domain_from_tool_name():
    payload = apply_source_naming({"channel": "ifind", "tool": "ifind.stock_financials"})

    assert payload["source_kind"] == "structured"
    assert payload["source_kind_label"] == "结构化数据"
    assert payload["source_name"] == "结构化数据"
    assert payload["source_key"] == "ifind:structured"


def test_apply_source_naming_for_web_site():
    payload = apply_source_naming(
        {
            "channel": "web",
            "tool": "mcp:web.search",
            "source_url": "https://finance.sina.com.cn/a",
        }
    )

    assert payload["source_name"] == "新浪财经"
    assert payload["source_key"] == "web:sina.com.cn"
    assert payload["source_site"] == "sina.com.cn"


def test_apply_source_naming_for_unknown_web_domain():
    payload = apply_source_naming(
        {"channel": "web", "tool": "mcp:web.search", "source_url": "https://finance.example.com/a"}
    )

    assert payload["source_name"] == "Example"


def test_apply_source_naming_keeps_cross_channel_keys_distinct():
    structured = apply_source_naming(
        {
            "channel": "ifind",
            "source_kind": "financial_report",
            "source_kind_label": "财报",
            "source_id": "ifind:financials",
        }
    )
    web = apply_source_naming(
        {"channel": "web", "source_url": "https://finance.sina.com.cn/a"}
    )
    unknown = apply_source_naming({"channel": "legacy"})

    assert len({structured["source_key"], web["source_key"], unknown["source_key"]}) == 3