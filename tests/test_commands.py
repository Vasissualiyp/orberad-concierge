"""The chip menu's commands. Every command is split again with ``shlex.split`` and compared with
the argv it was meant to be: a quoting mistake shows as a different list."""

from __future__ import annotations

import shlex
from dataclasses import replace

import pytest
from orberad.kernel.config import Config
from orberad.kernel.errors import NotFound, Refused

from orberad_concierge import commands
from planapp import ALICE, HERON, LYNX, SUB, Planned

HOSTS = [
    {"name": "box2", "ssh": "alice@192.0.2.2"},
    {"name": "evil", "ssh": "-oProxyCommand=true x"},
]


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("ORBERAD_HOST_NAME", "box1")
    from orberad.agents import records

    records.use(None)
    made = Planned()

    def menu(target, frm=None):
        return commands.menu(target, frm, made.app.reader, Config({"hosts": HOSTS}))

    return made, menu


def argvs(found):
    return {c["id"]: shlex.split(c["cmd"]) for c in found["commands"]}


def change(made, ref, **fields):
    made.backend._records[ref] = replace(made.backend._records[ref], **fields)
    made.app.__dict__.pop("reader", None)


def test_rows_from_elsewhere_and_from_the_agents_machine(world):
    _, menu = world
    remote = menu(f"agent:{HERON}")
    assert remote["from"] == "other" and remote["host"] == "box2" and remote["kind"] == "agent"
    assert remote["hosts"][:2] == ["box1", "box2"]
    a = argvs(remote)
    assert a["attach"] == ["orberad", "attach", "c3d4e"]
    assert a["peek"] == ["orberad", "peek", "c3d4e", "-n", "80"]
    assert a["transcript"] == ["orberad", "transcript", "c3d4e"]
    assert a["brief"] == ["orberad", "brief", "c3d4e"]
    assert a["send"] == ["orberad", "send", "c3d4e", "your message"]
    assert a["handoff"] == ["orberad", "handoff", "c3d4e", "--dry-run"]
    assert a["ssh-cwd"] == ["ssh", "-t", "alice@192.0.2.2", 'cd /srv/docs && exec "$SHELL" -l']
    assert a["git-status"] == ["ssh", "alice@192.0.2.2", "git -C /srv/docs status -sb"]
    assert "cd" not in a
    local = argvs(menu(f"agent:{HERON}", "box2"))
    assert local["cd"] == ["cd", "/srv/docs"]
    assert local["git-status"] == ["git", "-C", "/srv/docs", "status", "-sb"]
    assert "ssh-cwd" not in local
    assert argvs(menu("agent:c3d4e", "box1"))["ssh-cwd"] == a["ssh-cwd"]


def test_dead_agents_and_subagents_get_fewer_rows(world):
    _, menu = world
    assert list(argvs(menu(f"agent:{LYNX}"))) == ["attach", "transcript", "brief"]
    sub = argvs(menu(f"agent:{SUB}"))
    assert "send" in sub and "handoff" not in sub


def test_a_hostile_directory_stays_one_argument(world):
    made, menu = world
    cwd = "/srv/two words/o'clock $USER `date` ;true"
    change(made, HERON, cwd=cwd)
    a = argvs(menu(f"agent:{HERON}"))
    assert a["ssh-cwd"][3] == "cd " + shlex.quote(cwd) + ' && exec "$SHELL" -l'
    assert shlex.split(a["ssh-cwd"][3])[:2] == ["cd", cwd]
    assert shlex.split(a["git-status"][2]) == ["git", "-C", cwd, "status", "-sb"]
    assert argvs(menu(f"agent:{HERON}", "box2"))["cd"] == ["cd", cwd]


@pytest.mark.parametrize(
    "cwd",
    ["/a\nb", "/a\x00b", "/a\rb", "/a\u202eb", "/a\u2028b", "rel/dir", "~/x", "/" + "x" * 1100, ""],
)
def test_a_directory_that_could_hide_a_line_gives_no_row(world, cwd):
    made, menu = world
    change(made, HERON, cwd=cwd)
    got = argvs(menu(f"agent:{HERON}"))
    assert not {"cd", "ssh-cwd", "git-status"} & set(got) and "brief" in got


def test_an_alias_is_never_an_option(world):
    made, menu = world
    change(made, ALICE, host="evil")
    made.backend._records["evil/claude-a1b2c3d4e5f6"] = made.backend._records[ALICE]
    found = menu("host:evil")
    assert [c["id"] for c in found["commands"]] == ["ls"]
    assert "ProxyCommand" not in str(found["commands"])
    for bad in ("-oProxyCommand=x", "-J x", "a b", "a;b", "a\nb", "$(id)", "a`b`", "", "x" * 300):
        assert not commands.ALIAS_RE.fullmatch(bad), bad


def test_host_rows(world):
    _, menu = world
    remote = argvs(menu("host:box2"))
    assert remote["ssh"] == ["ssh", "alice@192.0.2.2"]
    assert remote["ls"] == ["orberad", "ls", "-a", "--host", "box2"]
    assert remote["tmux-ls"] == ["ssh", "alice@192.0.2.2", "tmux ls"]
    own = argvs(menu("host:box1", "box1"))
    assert own["tmux-ls"] == ["tmux", "ls"] and "ssh" not in own
    # a machine the fleet names but the list does not: no alias, so nothing over ssh
    assert list(argvs(menu("host:box3"))) == ["ls"]


def test_no_text_of_an_agent_or_model_reaches_a_command(world):
    made, menu = world
    canary = "MAGPIE'; reboot #"
    change(made, HERON, label=canary, task=canary, summary=canary, attention=canary, name=canary)
    found = menu(f"agent:{HERON}")
    assert found["commands"] and "MAGPIE" not in str(found)
    for command in found["commands"]:
        assert "\n" not in command["cmd"] and command["group"] in (
            "attach",
            "inspect",
            "files",
            "shell",
        )


def test_unknown_and_malformed_targets(world):
    _, menu = world
    for target in ("agent:nosuch", "host:nosuch"):
        with pytest.raises(NotFound):
            menu(target)
    for target in ("", "agent:", "group:g-docs", "x:y", "agent:a\nb", "host:" + "x" * 400, None):
        with pytest.raises(Refused) as error:
            menu(target)
        assert error.value.code == "bad_request"
    with pytest.raises(Refused):
        menu("host:box1", "nowhere")
