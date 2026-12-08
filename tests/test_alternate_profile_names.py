from types import SimpleNamespace
from base64 import urlsafe_b64decode, urlsafe_b64encode
import asyncio
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

from app.api.routes.client import (
    amnezia_import_key,
    amnezia_config_endpoint,
    amnezia_profile_allowed,
    alternate_profile_name,
    alternate_client_profiles,
    deduplicate_profiles,
    incy_profile_allowed,
    localized_profile_name,
    profile_identity,
    profile_name_for_node,
    wireguard_uri_config,
)


def test_alternate_profile_name_uses_configured_cascade_label():
    node = SimpleNamespace(region="RU|Россия")
    config = SimpleNamespace(
        config={
            "alternate_profile_labels": {
                "Reality": "🇺🇸 США (Reality)",
                "Reality 2": "🇵🇱 Польша (Reality)",
                "US-XHTTP": "🇺🇸 США (xHTTP)",
                "US-GRPC": "🇺🇸 США (gRPC)",
                "FI-REALITY": "🇫🇮 Финляндия (Reality)",
                "CH-REALITY": "🇨🇭 Швейцария",
            }
        }
    )

    name = alternate_profile_name(
        node,
        config,
        "vless://uuid@203.0.113.42:443?security=reality#REALITY",
        0,
        "Reality",
        443,
    )

    assert name == "🇺🇸 США (Reality)"

    poland_name = alternate_profile_name(
        node,
        config,
        "vless://uuid@203.0.113.42:443?security=reality#REALITY-2",
        1,
        "Reality 2",
        443,
    )

    assert poland_name == "🇵🇱 Польша (Reality)"

    xhttp_name = alternate_profile_name(
        node,
        config,
        "vless://uuid@203.0.113.42:443?type=xhttp&security=reality#US-XHTTP-vpn-137",
        2,
        "xHTTP",
        443,
        "US-XHTTP-vpn-137",
    )
    assert xhttp_name == "🇺🇸 США (xHTTP)"

    grpc_name = alternate_profile_name(
        node,
        config,
        "vless://uuid@203.0.113.42:443?type=grpc&security=reality#US-gRPC-vpn-137",
        3,
        "gRPC",
        443,
        "US-gRPC-vpn-137",
    )
    assert grpc_name == "🇺🇸 США (gRPC)"

    finland_name = alternate_profile_name(
        node,
        config,
        "vless://uuid@203.0.113.42:443?security=reality#FI-REALITY-vpn-137",
        4,
        "Reality",
        443,
        "FI-REALITY-vpn-137",
    )
    assert finland_name == "🇫🇮 Финляндия (Reality)"

    switzerland_name = alternate_profile_name(
        node,
        config,
        "vless://uuid@203.0.113.42:443?security=reality#CH-REALITY-vpn-137",
        5,
        "Reality",
        443,
        "CH-REALITY-vpn-137",
    )
    assert switzerland_name == "🇨🇭 Швейцария (Reality)"


def test_configured_country_only_label_keeps_actual_transport():
    node = SimpleNamespace(region="RU|Россия")
    config = SimpleNamespace(
        config={"alternate_profile_labels": {"US-XHTTP": "🇺🇸 США"}}
    )

    name = alternate_profile_name(
        node,
        config,
        "vless://uuid@203.0.113.42:443?type=xhttp&security=reality#US-XHTTP-vpn-137",
        0,
        "xHTTP",
        443,
        "US-XHTTP-vpn-137",
    )

    assert name == "🇺🇸 США (xHTTP)"


def test_alternate_profile_name_falls_back_to_transport_variant():
    node = SimpleNamespace(region="RU|Россия")
    config = SimpleNamespace(config={})

    name = alternate_profile_name(
        node,
        config,
        "vless://uuid@203.0.113.42:23691?security=reality#REALITY-2",
        0,
        "Reality 2",
        23691,
    )

    assert name == "🇷🇺 Россия (Reality)"


def test_exact_port_label_identifies_amneziawg_without_link_name():
    node = SimpleNamespace(region="RU|Россия")
    config = SimpleNamespace(config={
        "alternate_profile_labels": {"AmneziaWG 3.1": "🇸🇪 Швеция"},
        "alternate_profile_exact_labels": {"8445": "🇦🇱 Албания (AmneziaWG 3.1)"},
    })

    assert alternate_profile_name(
        node, config, "vpn://encoded", 0, "AmneziaWG 3.1", 8445
    ) == "🇦🇱 Албания (AmneziaWG 3.1)"
    assert alternate_profile_name(
        node, config, "vpn://encoded", 0, "AmneziaWG 3.1", 8443
    ) == "🇸🇪 Швеция (AmneziaWG 3.1)"


def test_incy_allows_labeled_ru_cascade_reality_profiles():
    assert incy_profile_allowed(
        "vless://uuid@203.0.113.42:443?security=reality#REALITY",
        "RU|Россия",
        "🇺🇸 США (Reality)",
    )
    assert incy_profile_allowed(
        "vless://uuid@203.0.113.42:443?security=reality#REALITY-2",
        "RU|Россия",
        "🇵🇱 Польша (Reality)",
    )
    assert incy_profile_allowed(
        "vless://uuid@203.0.113.42:443?type=xhttp&security=reality#US-XHTTP",
        "RU|Россия",
        "🇺🇸 США (xHTTP)",
    )
    assert incy_profile_allowed(
        "vless://uuid@203.0.113.42:443?type=grpc&security=reality#FI-gRPC",
        "RU|Россия",
        "🇫🇮 Финляндия (gRPC)",
    )


def test_kit_profile_names_use_country_and_actual_transport():
    node = SimpleNamespace(region="RU|Россия")
    config = SimpleNamespace(config={})

    expected = {
        "US-XHTTP": (
            "vless://uuid@203.0.113.42:443?type=xhttp&security=reality#US-XHTTP-vpn-140",
            "🇺🇸 США (xHTTP)",
        ),
        "PL-gRPC": (
            "vless://uuid@203.0.113.42:443?type=grpc&security=reality#PL-gRPC-vpn-140",
            "🇵🇱 Польша (gRPC)",
        ),
        "FI-REALITY": (
            "vless://uuid@203.0.113.42:443?type=tcp&security=reality#FI-REALITY-vpn-140",
            "🇫🇮 Финляндия (Reality)",
        ),
    }
    for _key, (uri, label) in expected.items():
        assert localized_profile_name(node, uri, 0) == label
        assert profile_name_for_node(node, config, uri, 0) == label
        assert incy_profile_allowed(uri, node.region, label)


def test_incy_uses_uri_transport_not_display_label():
    uri = "vless://uuid@203.0.113.42:443?type=grpc&security=reality#FI-gRPC"
    assert incy_profile_allowed(uri, "RU|Россия", "🇺🇸 США (Reality)")
    unsupported = "vless://uuid@203.0.113.42:443?type=tcp&security=none#US-RAW"
    assert not incy_profile_allowed(unsupported, "RU|Россия", "🇺🇸 США (Reality)")


def test_amneziawg_and_wireguard_have_distinct_names():
    node = SimpleNamespace(region="SE|Швеция")
    assert localized_profile_name(node, "vpn://encoded#vpn-167", 0) == "🇸🇪 Швеция (AmneziaWG)"
    assert localized_profile_name(node, "wireguard://key@host:51820", 0) == "🇸🇪 Швеция (WireGuard)"


def test_amneziawg31_uses_embedded_endpoint_and_actual_protocol():
    config = (
        "[Interface]\nPrivateKey = client\nAddress = 10.88.31.2/32\n"
        "HeaderProtectionKey = protection\nContentPaddingAddition = 0-32\n"
        "\n[Peer]\nPublicKey = server\nEndpoint = 203.0.113.42:51822\n"
    )
    uri = "vpn://" + urlsafe_b64encode(config.encode()).decode().rstrip("=")
    assert amnezia_config_endpoint(uri) == ("203.0.113.42", 51822)
    node = SimpleNamespace(region="RU|Россия")
    settings = SimpleNamespace(config={"alternate_profile_labels": {"AmneziaWG 3.1": "🇸🇪 Швеция"}})
    assert profile_name_for_node(node, settings, uri, 0) == "🇸🇪 Швеция (AmneziaWG 3.1)"
    assert not incy_profile_allowed(uri, "RU|Россия")


def test_amnezia_endpoint_rejects_invalid_and_ambiguous_configs():
    assert amnezia_config_endpoint("vpn://invalid") is None
    for endpoint in ("host:99999", "user@host:51822", "host:51822/path", "host"):
        config = "[Peer]\nEndpoint = " + endpoint + "\n"
        uri = "vpn://" + urlsafe_b64encode(config.encode()).decode()
        assert amnezia_config_endpoint(uri) is None


def test_alternate_amnezia_profile_is_selected_by_embedded_ru_endpoint():
    config = (
        "[Interface]\nPrivateKey = client\nAddress = 10.88.31.2/32\n"
        "HeaderProtectionKey = protection\n\n[Peer]\nPublicKey = server\n"
        "Endpoint = 203.0.113.42:51822\n"
    )
    uri = "vpn://" + urlsafe_b64encode(config.encode()).decode().rstrip("=")
    foreign = "vpn://" + urlsafe_b64encode(config.replace("203.0.113.42", "198.51.100.23").encode()).decode()
    node = SimpleNamespace(id=4, ip_address="203.0.113.42", region="RU|Россия", latency_ms=30)
    config_row = SimpleNamespace(config={
        "share_address": "203.0.113.42", "alternate_profile_links": True,
        "api_address": "https://panel.example/", "alternate_profile_labels": {"AmneziaWG 3.1": "🇸🇪 Швеция"},
    })
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [(node, config_row)])))
    client = SimpleNamespace(id=137, node_id=3, protocol="vless")
    source = SimpleNamespace(config={"alternate_node_ids": [4]})
    with patch("app.api.routes.client.ThreeXUIClient") as panel, patch("app.api.routes.client.node_accepts_clients", return_value=True):
        panel.return_value.get_client_links = AsyncMock(return_value=[uri, foreign])
        profiles = asyncio.run(alternate_client_profiles(db, client, source))
    assert len(profiles) == 1
    assert profiles[0]["name"] == "🇸🇪 Швеция (AmneziaWG 3.1)"
    assert profiles[0]["wireguard_config"] == config


def test_self_alternate_only_publishes_named_cascades():
    node = SimpleNamespace(id=4, ip_address="203.0.113.42", region="RU|Россия", latency_ms=30)
    config_row = SimpleNamespace(config={
        "share_address": node.ip_address,
        "alternate_profile_links": True,
        "profiles_via_alternate_only": True,
        "alternate_profile_exact_labels_only": True,
        "alternate_profile_exact_labels": {
            "BY-REALITY": "🇧🇾 Беларусь (TCP Reality)",
            "CH-REALITY": "🇨🇭 Швейцария (TCP Reality)",
            "51827": "🇧🇾 Беларусь (WireGuard)",
        },
    })
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [(node, config_row)])))
    client = SimpleNamespace(id=137, node_id=node.id, protocol="vless")
    links = [
        "vless://id@203.0.113.42:443?security=reality&sni=ru.example#REALITY-vpn-137",
        "vless://id@203.0.113.42:443?security=reality&sni=by.example#BY-REALITY-vpn-137",
        "vless://id@203.0.113.42:443?security=reality&sni=ch.example#CH-REALITY-vpn-137",
        "wireguard://private@203.0.113.42:51820#WireGuard-vpn-137",
        "wireguard://private@203.0.113.42:51827#BY-WireGuard-vpn-137",
    ]
    with patch("app.api.routes.client.ThreeXUIClient") as panel, patch("app.api.routes.client.node_accepts_clients", return_value=True):
        panel.return_value.get_client_links = AsyncMock(return_value=links)
        profiles = asyncio.run(alternate_client_profiles(db, client, config_row))
    assert [profile["name"] for profile in profiles] == [
        "🇧🇾 Беларусь (TCP Reality)",
        "🇨🇭 Швейцария (TCP Reality)",
        "🇧🇾 Беларусь (WireGuard)",
    ]


def test_alternate_profiles_exclude_only_the_configured_protocol_and_port():
    node = SimpleNamespace(id=4, ip_address="203.0.113.42", region="RU|Россия", latency_ms=30)
    config_row = SimpleNamespace(config={
        "share_address": node.ip_address,
        "alternate_profile_links": True,
        "profiles_via_alternate_only": True,
        "alternate_profile_excluded_endpoints": ["tuic:8444"],
    })
    db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [(node, config_row)])))
    client = SimpleNamespace(id=137, node_id=node.id, protocol="vless")
    links = [
        "tuic://id:secret@203.0.113.42:8444#TUIC-vpn-137",
        "tuic://id:secret@203.0.113.42:9444#ALT-TUIC-vpn-137",
        "hysteria2://secret@203.0.113.42:8444#Hysteria2-vpn-137",
    ]
    with patch("app.api.routes.client.ThreeXUIClient") as panel, patch("app.api.routes.client.node_accepts_clients", return_value=True):
        panel.return_value.get_client_links = AsyncMock(return_value=links)
        profiles = asyncio.run(alternate_client_profiles(db, client, config_row))
    assert [(profile["protocol"], urlsplit(profile["config"]).port) for profile in profiles] == [
        ("tuic", 9444),
        ("hysteria2", 8444),
    ]


def test_amnezia_import_filters_unsupported_transports():
    assert amnezia_profile_allowed("vless://id@example.com:443?security=reality&type=tcp")
    assert amnezia_profile_allowed("vless://id@example.com:443?security=tls&type=ws")
    assert amnezia_profile_allowed("vless://id@example.com:443?security=reality&type=grpc")
    assert amnezia_profile_allowed("trojan://secret@example.com:443?type=grpc")
    assert amnezia_profile_allowed("ss://method:secret@example.com:443")
    assert amnezia_profile_allowed("vpn://encoded")
    assert amnezia_profile_allowed("wireguard://private@example.com:51820?address=10.8.1.2/32&publickey=server")
    assert not amnezia_profile_allowed("vless://id@example.com:443?type=xhttp")
    assert not amnezia_profile_allowed("hysteria2://secret@example.com:443")
    assert not amnezia_profile_allowed("tuic://id:secret@example.com:443")
    assert not amnezia_profile_allowed("ss://method:secret@example.com:443?plugin=v2ray-plugin")


def test_wireguard_uri_converts_to_amnezia_import_file():
    config = wireguard_uri_config(
        "wireguard://private-key@203.0.113.42:51820"
        "?address=10.8.1.2%2F32&publickey=server-key&mtu=1420"
    )
    assert "PrivateKey = private-key\n" in config
    assert "Address = 10.8.1.2/32\n" in config
    assert "PublicKey = server-key\n" in config
    assert "Endpoint = 203.0.113.42:51820\n" in config
    assert wireguard_uri_config("vless://id@example.com:443") is None


def test_wireguard_can_be_pasted_into_amnezia_as_text_key():
    uri = (
        "wireguard://private-key@203.0.113.42:51820"
        "?address=10.8.1.2%2F32&publickey=server-key"
    )
    key = amnezia_import_key({"config": uri})
    assert key.startswith("vpn://")
    encoded = key.removeprefix("vpn://")
    config = urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
    assert config == wireguard_uri_config(uri)
    assert amnezia_import_key({"config": "vless://id@example.com:443?type=xhttp"}) is None


def test_profile_deduplication_ignores_label_but_keeps_transport_parameters():
    first = "vless://uuid@203.0.113.42:443?security=reality&type=grpc#US-gRPC"
    duplicate = "vless://uuid@203.0.113.42:443?type=grpc&security=reality#🇺🇸 США (gRPC)"
    other = "vless://uuid@203.0.113.42:443?type=grpc&security=reality&sni=pl.example#PL-gRPC"

    assert profile_identity(first) == profile_identity(duplicate)
    assert profile_identity(first) != profile_identity(other)
    assert len(deduplicate_profiles([{"config": first}, {"config": duplicate}, {"config": other}])) == 2
