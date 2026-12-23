import json
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import Mock, patch

import pytest

from kitchendash.config import Outlook
from kitchendash.graph import Graph, signin_error
from kitchendash.state import ProviderError, State, atomic_write


def test_private_cache_survives_restart_and_failure_keeps_data(tmp_path):
    state = State()
    state.success("calendar", {"events": []}, tmp_path)
    restored = State()
    restored.load(tmp_path)
    restored.failure("calendar", ProviderError("Outlook sign-in required", auth=True))
    snapshot = restored.snapshot()["calendar"]
    assert snapshot.data == {"events": []}
    assert snapshot.auth_required
    assert snapshot.updated is not None


def test_bad_cache_schema_is_ignored(tmp_path, caplog):
    atomic_write(
        tmp_path / "calendar.json",
        json.dumps(
            {
                "updated": datetime.now(UTC).isoformat(),
                "data": {"events": "invalid"},
            }
        ).encode(),
    )
    state = State()
    state.load(tmp_path)
    assert state.snapshot()["calendar"].data is None
    assert "invalid calendar cache" in caplog.text


def test_unconfigured_outlook_never_launches_browser(config):
    graph = Graph(config)
    with patch("msal.PublicClientApplication") as client:
        with pytest.raises(ProviderError, match="setup required") as error:
            graph.token()
    assert error.value.auth
    client.assert_not_called()


def test_silent_renewal_is_saved_and_reloaded(config):
    config = replace(config, outlook=Outlook(client_id="11111111-1111-1111-1111-111111111111"))
    graph = Graph(config)
    app = Mock()
    app.get_accounts.return_value = [{"home_account_id": "account"}]

    def renew(*_, **__):
        graph.cache.add(
            {
                "client_id": config.outlook.client_id,
                "scope": ["Calendars.Read"],
                "token_endpoint": config.outlook.authority + "/oauth2/v2.0/token",
                "response": {
                    "access_token": "test-only-token",
                    "refresh_token": "test-only-refresh",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                },
            }
        )
        return {"access_token": "test-only-token"}

    app.acquire_token_silent_with_error.side_effect = renew
    with patch("msal.PublicClientApplication", return_value=app):
        assert graph.token() == "test-only-token"
    assert config.token_path.is_file()
    restored = Graph(config)
    restored._reload()
    tokens = list(restored.cache.search("RefreshToken"))
    assert tokens[0]["secret"] == "test-only-refresh"


def test_auth_revocation_is_visible(config):
    config = replace(config, outlook=Outlook(client_id="11111111-1111-1111-1111-111111111111"))
    app = Mock()
    app.get_accounts.return_value = [{}]
    app.acquire_token_silent_with_error.return_value = {"error": "invalid_grant"}
    with patch("msal.PublicClientApplication", return_value=app):
        with pytest.raises(ProviderError) as error:
            Graph(config).token()
    assert error.value.auth


def test_graph_throttle_uses_retry_after(config):
    graph = Graph(config)
    response = Mock(status_code=429, headers={"Retry-After": "120"})
    with patch.object(graph, "token", return_value="test-only-token"):
        with patch.object(graph.session, "get", return_value=response):
            with pytest.raises(ProviderError) as error:
                graph.get("me/calendarView")
    assert error.value.retry_after == 120


def test_pagination_cannot_forward_bearer_to_other_hosts(config):
    with pytest.raises(ProviderError, match="pagination URL"):
        Graph(config).get("https://example.com/private")


def test_cancelled_signin_preserves_previous_account_cache(config):
    config = replace(config, outlook=Outlook(client_id="11111111-1111-1111-1111-111111111111"))
    config.token_path.write_text('{"previous": "test-only-cache"}')
    app = Mock()
    app.initiate_device_flow.return_value = {"user_code": "TEST-ONLY", "message": "test sign-in"}
    app.acquire_token_by_device_flow.return_value = {"error": "authorization_declined"}
    with patch("msal.PublicClientApplication", return_value=app):
        with pytest.raises(ProviderError, match="authorization_declined"):
            Graph(config).signin(output=Mock())
    assert config.token_path.read_text() == '{"previous": "test-only-cache"}'


def test_new_signin_discards_old_account_and_calendar_manifest(config):
    config = replace(config, outlook=Outlook(client_id="11111111-1111-1111-1111-111111111111"))
    graph = Graph(config)
    previous_cache = graph.cache
    State().success("calendar", {"events": []}, config.state_dir)
    app = Mock()
    app.initiate_device_flow.return_value = {"user_code": "TEST-ONLY", "message": "test sign-in"}
    app.acquire_token_by_device_flow.return_value = {"access_token": "test-only-token"}
    with patch("msal.PublicClientApplication", return_value=app):
        graph.signin(output=Mock())
    assert graph.cache is not previous_cache
    assert not (config.state_dir / "calendar.json").exists()


def test_device_flow_error_identifies_public_client_setting_without_leaking_payload(config):
    config = replace(config, outlook=Outlook(client_id="11111111-1111-1111-1111-111111111111"))
    app = Mock()
    app.initiate_device_flow.return_value = {
        "error": "invalid_client",
        "error_description": "AADSTS70002: client must be marked as 'mobile'. PRIVATE_APP_NAME",
        "access_token": "test-only-private-token",
    }
    with patch("msal.PublicClientApplication", return_value=app):
        with pytest.raises(ProviderError) as error:
            Graph(config).signin(output=Mock())
    message = str(error.value)
    assert "AADSTS70002" in message
    assert "Allow public client flows" in message
    assert "Mobile and desktop applications" in message
    assert "PRIVATE_APP_NAME" not in message
    assert "test-only-private-token" not in message
    app.acquire_token_by_device_flow.assert_not_called()


def test_malformed_error_does_not_log_arbitrary_server_text():
    error = signin_error({"error": "test-only-private-token", "error_description": None}, "failed")
    assert "unknown_error" in str(error)
    assert "test-only-private-token" not in str(error)
