import tomllib
from pathlib import Path

import pytest

from mintage.notify import vapid


def test_generated_keys_have_the_web_push_shapes():
    private, public = vapid.generate_keys()
    assert "=" not in private + public
    assert len(vapid.b64url_decode(private)) == 32
    raw_public = vapid.b64url_decode(public)
    assert len(raw_public) == 65 and raw_public[0] == 4  # uncompressed P-256 point
    assert vapid.public_from_private(private) == public


@pytest.mark.parametrize("bad", ["", "abc", "x" * 42 + "!", vapid.b64url(b"\0" * 32),
                                 vapid.b64url(b"\1" * 31)])
def test_public_from_private_rejects_bad_keys(bad):
    with pytest.raises(vapid.VapidKeyError):
        vapid.public_from_private(bad)


def test_main_prints_env_lines(capsys):
    vapid.main()
    lines = capsys.readouterr().out.splitlines()
    public = next(line for line in lines if line.startswith("VAPID_PUBLIC_KEY="))
    private = next(line for line in lines if line.startswith("VAPID_PRIVATE_KEY="))
    assert vapid.public_from_private(private.split("=", 1)[1]) == public.split("=", 1)[1]


def test_console_script_is_declared():
    data = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())
    assert data["project"]["scripts"]["mintage-vapid-keys"] == "mintage.notify.vapid:main"
