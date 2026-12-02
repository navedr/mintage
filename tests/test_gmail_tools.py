import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from mintage.gmail.service import EmailService
from mintage.gmail.tools import register_email_tools
from mintage.store import email_repo
from tests.gmail_fakes import FakeGoogle, gmsg

NAMES = {"search_email", "read_email", "read_thread", "list_labels", "read_attachment"}


@pytest.fixture
def mcp(engine, cipher):
    google = FakeGoogle()
    with engine.begin() as c:
        email_repo.upsert_account(c, address="a@example.com",
                                  refresh_token_enc=cipher.encrypt("rt-a"), now="2026-12-02")
    google.mailboxes["rt-a"] = [gmsg("m1", subject="Receipt")]
    server = FastMCP("t")
    register_email_tools(server, EmailService(engine, google, cipher))
    return server


async def test_tools_are_registered_read_only_with_untrusted_note(mcp):
    async with Client(mcp) as client:
        tools = {t.name: t for t in await client.list_tools()}
    assert set(tools) == NAMES
    for t in tools.values():
        assert t.annotations.read_only_hint is True and t.annotations.destructive_hint is False
        assert "untrusted" in t.description


async def test_search_and_errors(mcp):
    async with Client(mcp) as client:
        out = await client.call_tool("search_email", {"query": "receipt"})
        assert out.structured_content["messages"][0]["subject"] == "Receipt"
        with pytest.raises(ToolError, match="id must be"):
            await client.call_tool("read_email", {"id": "nope"})
