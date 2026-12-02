import pytest
from fastmcp import Client, FastMCP

from opencloud_mcp_gateway import server as gw


class DummyToken:
    def __init__(self, login):
        self.claims = {"login": login}


class Ctx:
    def __init__(self, token):
        self.token = token


AUTH_VARS = ("GITHUB_CLIENT_ID", "GITHUB_CLIENT_SECRET", "GITHUB_CLIENT_ID_FILE",
             "GITHUB_CLIENT_SECRET_FILE", "MCP_BASE_URL", "ALLOWED_GITHUB_USERS")
OC_VARS = ("OPENCLOUD_URL", "OPENCLOUD_USER", "OPENCLOUD_APP_TOKEN",
           "OPENCLOUD_APP_TOKEN_FILE", "OPENCLOUD_MCP_READ_ONLY",
           "OPENCLOUD_MCP_TOOLSETS", "OPENCLOUD_MCP_BIN")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in AUTH_VARS + OC_VARS:
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def fake_bin(tmp_path, monkeypatch):
    binary = tmp_path / "opencloud-mcp"
    binary.write_text("#!/bin/sh\nexit 0\n")
    binary.chmod(0o755)
    monkeypatch.setenv("OPENCLOUD_MCP_BIN", str(binary))
    monkeypatch.setenv("OPENCLOUD_URL", "https://cloud.example.com")
    monkeypatch.setenv("OPENCLOUD_USER", "agent")
    monkeypatch.setenv("OPENCLOUD_APP_TOKEN", "four word app token")
    return binary


def test_allowlist_check():
    check = gw._github_user_allowlist({"crosbyh"})
    assert check(Ctx(DummyToken("crosbyh")))
    assert check(Ctx(DummyToken("CrosbyH")))
    assert not check(Ctx(DummyToken("mallory")))
    assert not check(Ctx(None))


def test_upstream_defaults_to_read_only(fake_bin):
    transport = gw.build_upstream()()
    assert transport.command == str(fake_bin)
    assert transport.args == ["--read-only"]


def test_upstream_read_write_and_toolsets(fake_bin, monkeypatch):
    monkeypatch.setenv("OPENCLOUD_MCP_READ_ONLY", "false")
    monkeypatch.setenv("OPENCLOUD_MCP_TOOLSETS", "spaces,files,search")
    assert gw.build_upstream()().args == ["--toolsets", "spaces,files,search"]


def test_upstream_env_is_minimal(fake_bin, monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "gh-secret")
    env = gw.build_upstream()().env
    assert env["OPENCLOUD_APP_TOKEN"] == "four word app token"
    assert "GITHUB_CLIENT_SECRET" not in env


def test_each_session_gets_its_own_transport(fake_bin):
    make_transport = gw.build_upstream()
    assert make_transport() is not make_transport()


def test_app_token_from_file(fake_bin, monkeypatch, tmp_path):
    monkeypatch.delenv("OPENCLOUD_APP_TOKEN")
    secret = tmp_path / "token"
    secret.write_text("token from a file\n")
    monkeypatch.setenv("OPENCLOUD_APP_TOKEN_FILE", str(secret))
    assert gw.build_upstream()().env["OPENCLOUD_APP_TOKEN"] == "token from a file"


@pytest.mark.parametrize("missing", ["OPENCLOUD_URL", "OPENCLOUD_USER", "OPENCLOUD_APP_TOKEN"])
def test_upstream_requires_settings(fake_bin, monkeypatch, missing):
    monkeypatch.delenv(missing)
    with pytest.raises(SystemExit):
        gw.build_upstream()


def test_auth_requires_allowlist(monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "id")
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "secret")
    monkeypatch.setenv("MCP_BASE_URL", "https://mcp.example.com")
    with pytest.raises(SystemExit):
        gw.build_auth()


def test_auth_needs_both_github_values(monkeypatch):
    monkeypatch.setenv("GITHUB_CLIENT_ID", "id")
    with pytest.raises(SystemExit):
        gw.build_auth()


async def test_proxies_upstream_tools():
    upstream = FastMCP("fake-opencloud")

    @upstream.tool
    def list_spaces() -> list[str]:
        """List spaces."""
        return ["Personal", "Agents"]

    gateway = gw.create_server(upstream)
    async with Client(gateway) as client:
        tools = {t.name for t in await client.list_tools()}
        result = await client.call_tool("list_spaces", {})
    assert tools == {"list_spaces"}
    assert result.data == ["Personal", "Agents"]
