import pytest

import asyncio

from nse_v2.auth import AuthError, _session, generate_totp
from nse_v2.adapters.dhan import DhanReadOnlyAdapter, ProviderError, ProviderState


def test_rfc6238_totp_vector():
    # RFC 6238 SHA-1 test secret, time 59.
    assert generate_totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", at=59) == "94287082"[-6:]


def test_auth_error_never_contains_request_material():
    error = AuthError("AUTH_REJECTED", "Dhan token generation rejected")
    assert "pin=" not in str(error).lower()
    assert "totp=" not in str(error).lower()
    assert "https://" not in str(error).lower()


def test_remote_error_is_not_reported_as_protocol_schema_error(monkeypatch):
    class Response:
        status_code = 200
        def json(self): return {"status": "error", "message": ""}
    class Session:
        trust_env = False; verify = True; max_redirects = 0
        def post(self, *args, **kwargs): return Response()
    monkeypatch.setattr("nse_v2.auth._session", lambda: Session())
    monkeypatch.setattr("nse_v2.auth.generate_totp", lambda _: "000000")
    with pytest.raises(AuthError, match="rejected") as exc:
        from nse_v2.auth import generate_access_token
        generate_access_token(__import__('nse_v2.auth', fromlist=['DhanLongLivedCredentials']).DhanLongLivedCredentials('c','123456','A' * 16))
    assert exc.value.code == "AUTH_REMOTE_REJECTED"


def test_auth_http_boundary_disables_proxy_and_redirects():
    session = _session()
    assert session.trust_env is False
    assert session.verify is True
    assert session.max_redirects == 0


def test_401_causes_one_controlled_regeneration(monkeypatch):
    class Transport:
        def __init__(self): self.calls = 0
        async def connect(self, client, token):
            self.calls += 1
            if self.calls == 1:
                raise ProviderError(ProviderState.AUTH_REJECTED, "rejected")
        async def disconnect(self): pass
    monkeypatch.setattr("nse_v2.adapters.dhan.acquire_token", lambda: ("client", "fresh", "expiry"))
    async def scenario():
        adapter = DhanReadOnlyAdapter(Transport(), credentials=("client", "old"))
        await adapter.connect()
        assert adapter.connected is True
        assert adapter.credentials == ("client", "fresh")
        assert adapter.transport.calls == 2
    asyncio.run(scenario())


def test_valid_cached_token_skips_generation(monkeypatch, tmp_path):
    import nse_v2.auth as auth
    from datetime import datetime, timezone, timedelta
    monkeypatch.setattr(auth, "_load_runtime_token", lambda: "CACHED")
    monkeypatch.setattr(auth, "load_credentials", lambda: auth.DhanLongLivedCredentials("c", "123456", "A" * 16))
    monkeypatch.setattr(auth, "validate_profile", lambda token: {"tokenValidity": "valid"})
    monkeypatch.setattr(auth, "generate_access_token", lambda _: (_ for _ in ()).throw(AssertionError("generation raced cache")))
    assert auth.acquire_token()[1] == "CACHED"
