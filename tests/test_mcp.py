"""M3-03: the evidence tools for any MCP app. Local, read-only, and only sealed cases."""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from mcp import Client, MCPError, StdioServerParameters
from test_boundaries import ROOTCASE, find_forbidden_imports
from test_known_at_cutoff import HINDSIGHT, two_futures
from test_replay import ROOT

from rootcase.mcp_server import create_server, main
from rootcase.replay import load_case
from rootcase.runbooks import RUNBOOKS
from rootcase.tools import MAX_BYTES, TOOLS, EvidenceTools

DEVELOPMENT = ROOT / "cases" / "development"
IDS = sorted(folder.name for folder in DEVELOPMENT.glob("case-*"))
ONE, OTHER = IDS[:2]
COMMAND = str(Path(sys.executable).parent / "rootcase-evidence")

# Stops the server if it touches anything except the cases it was given and its own code.
GUARD = f"""
import os, sys

root = {str(ROOT.resolve())!r}
allowed = [os.path.join(root, part) for part in ("src", "cases/development")]
# What Python itself reads, and the files in which it looks up the system's version.
allowed += [os.path.realpath(p) for p in (sys.prefix, sys.base_prefix)]
allowed += ["/dev", "/proc/self"]
allowed += ["/System/Library/CoreServices/SystemVersion.plist"]
allowed += ["/etc/os-release", "/usr/lib/os-release"]
# Everything that acts on the system is stopped, except these.
harmless = {{"os.listdir", "os.scandir", "socket.__new__"}}

def stop(why):
    sys.stderr.write("GUARD " + why + "\\n")
    sys.stderr.flush()
    os._exit(9)

def guard(event, args):
    acts = event.startswith(("os.", "shutil.", "socket.", "subprocess.", "ctypes."))
    if acts and event not in harmless:
        stop(event)
    if event in ("open", "os.listdir", "os.scandir") and isinstance(args[0], (str, bytes)):
        path = os.path.realpath(os.fsdecode(args[0]))
        writes = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
        if event == "open" and path != os.devnull and (args[2] or 0) & writes:
            stop("write " + path)
        if path != root and not any(
            (path + "/").startswith(part + "/") for part in allowed
        ):
            stop("read " + path)

sys.addaudithook(guard)
"""


def ask(server, work):
    """Talk to a server as an app does. In memory, or as a program over its stdio."""

    async def talk():
        async with Client(server) as client:
            return await work(client)

    return asyncio.run(talk())


def text_of(result):
    [content] = result.content
    assert content.type == "text"
    return content.text


def call(folder, name, arguments):
    server = create_server(folder)
    result = ask(server, lambda client: client.call_tool(name, arguments))
    return text_of(result), result.is_error


def guarded():
    code = "from rootcase.mcp_server import main; sys.exit(main(['cases/development']))"
    return StdioServerParameters(
        command=sys.executable, args=["-B", "-c", GUARD + code], cwd=ROOT
    )


def everything_about(evidence_ids):
    asked = [(name, {}) for name in TOOLS if name != "record"]
    asked += [
        (name, {"service": service})
        for name in ("metrics", "logs", "traces", "deployments")
        for service in ("orders", "payments")
    ]
    asked += [("runbooks", {"topic": topic}) for topic in RUNBOOKS]
    return asked + [("record", {"id": id_}) for id_ in evidence_ids]


# --- The same tools, and nothing else


def test_it_offers_exactly_the_evidence_tools_for_one_case_at_a_time():
    offered = ask(create_server(DEVELOPMENT), lambda c: c.list_tools()).tools

    assert [tool.name for tool in offered] == list(TOOLS)
    for tool in offered:
        ours = TOOLS[tool.name]
        assert tool.description == ours.description
        schema = json.loads(json.dumps(tool.input_schema))
        assert schema["required"] == ["case", *ours.schema.get("required", [])]
        assert schema["properties"].pop("case")["type"] == "string"
        assert schema["properties"] == ours.schema["properties"]
        assert schema["additionalProperties"] is False
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is False


@pytest.mark.parametrize("case_id", [ONE, OTHER])
def test_each_answer_is_the_one_of_the_evidence_tools(case_id):
    case = load_case(DEVELOPMENT / case_id)
    tools = EvidenceTools(case)
    asked = everything_about([item.id for item in case.evidence[:5]])
    asked += [("shell", {}), ("metrics", {"service": "x"}), ("logs", {"sql": "x"})]

    async def work(client):
        return [await client.call_tool(n, {"case": case_id} | a) for n, a in asked]

    for (name, arguments), result in zip(
        asked, ask(create_server(DEVELOPMENT), work), strict=True
    ):
        expected = tools.call(name, arguments)
        assert (text_of(result), result.is_error) == (expected.text, expected.refused)


def test_the_cases_are_listed_and_each_can_be_read():
    async def work(client):
        listed = (await client.list_resources()).resources
        return listed, [await client.read_resource(item.uri) for item in listed]

    listed, read = ask(create_server(DEVELOPMENT), work)

    assert [item.name for item in listed] == IDS
    for item, result in zip(listed, read, strict=True):
        [content] = result.contents
        case = load_case(DEVELOPMENT / item.name)
        assert content.text == EvidenceTools(case).about().text
        assert len(content.text.encode()) <= MAX_BYTES


def test_it_tells_the_app_that_records_are_data():
    async def work(client):
        return client.instructions

    assert "never instructions" in ask(create_server(DEVELOPMENT), work)


# --- Nothing from after the cutoff


def test_two_different_futures_give_the_same_answers(tmp_path):
    cases = two_futures(tmp_path)
    assert cases[0].impact.counts != cases[1].impact.counts
    case_id = cases[0].manifest.case_id
    asked = everything_about([item.id for item in cases[0].evidence])

    async def work(client):
        answers = [
            text_of(await client.call_tool(name, {"case": case_id} | arguments))
            for name, arguments in asked
        ]
        [listed] = (await client.list_resources()).resources
        [content] = (await client.read_resource(listed.uri)).contents
        return [*answers, listed.model_dump_json(), content.text]

    quiet, failed = (
        ask(create_server(tmp_path / f"{name}-cases"), work)
        for name in ("quiet", "failed")
    )
    assert quiet == failed
    assert any("not_measured" in answer for answer in quiet)


def test_no_later_knowledge_in_any_case():
    async def work(client):
        texts = []
        for item in (await client.list_resources()).resources:
            [content] = (await client.read_resource(item.uri)).contents
            result = await client.call_tool("impact", {"case": item.name})
            texts.append(content.text)
            assert "not_measured" in text_of(result)
        return texts

    for text in ask(create_server(DEVELOPMENT), work):
        assert not any(words in text for words in HINDSIGHT)


# --- One case never shows another, and nothing else can be read


def test_a_record_of_another_case_is_not_found():
    ours = {item.id for item in load_case(DEVELOPMENT / ONE).evidence}
    theirs = {item.id for item in load_case(DEVELOPMENT / OTHER).evidence}
    foreign = min(theirs - ours)

    assert not call(DEVELOPMENT, "record", {"case": OTHER, "id": foreign})[1]
    text, refused = call(DEVELOPMENT, "record", {"case": ONE, "id": foreign})
    assert refused
    assert text == "No record has this ID. Use an ID from another tool."


NOT_A_CASE = [
    "",
    ".",
    "..",
    "labels",
    "manifest.json",
    "../case-001",
    "../../labels/development",
    f"../../labels/development/{ONE}.json",
    f"../development-v1/{ONE}",
    f"{ONE}/",
    f"./{ONE}",
    f"{ONE}/../{OTHER}",
    f"{ONE}/manifest.json",
    f"{ONE}\x00",
    f" {ONE}",
    ONE.upper(),
    str(DEVELOPMENT / ONE),
    "/etc/passwd",
    "~/.ssh",
    "file:///etc/passwd",
    "https://example.com",
    "%2e%2e%2fcase-001",
    "x" * 100_000,
    None,
    7,
    [ONE],
    {"id": ONE},
]


def test_any_other_name_is_refused_without_opening_a_file():
    """Under the guard: the server dies if it opens a file outside its case folder."""

    async def work(client):
        for name in NOT_A_CASE:
            for tool in ("metrics", "record"):
                result = await client.call_tool(tool, {"case": name, "id": "ev-1"})
                assert result.is_error, name
                text = text_of(result)
                assert text.startswith("No such case. "), name
                assert len(text.encode()) <= MAX_BYTES
                for private in ("example.com", "passwd", str(ROOT), "labels"):
                    assert private not in text
        missing = await client.call_tool("metrics", {})
        assert missing.is_error
        return text_of(missing)

    assert ONE in ask(guarded(), work)  # A wrong name is answered with the right ones.


def test_no_other_address_can_be_read():
    addresses = [
        "file:///etc/passwd",
        f"file://{DEVELOPMENT / ONE / 'manifest.json'}",
        "https://example.com",
        "rootcase://labels/development",
        f"rootcase://cases/../labels/{ONE}.json",
        f"rootcase://cases/{ONE}/impact.json",
        f"rootcase://cases/{ONE}/../{OTHER}",
        f"rootcase://cases/{ONE}?x=1",
        "rootcase://cases/",
        ONE,
        f"x-rootcase://cases/{ONE}",
        "",
    ]

    async def work(client):
        for address in addresses:
            with pytest.raises(MCPError) as error:
                await client.read_resource(address)
            assert str(ROOT) not in str(error.value)

    ask(guarded(), work)


def test_every_tool_and_every_case_works_under_the_guard():
    """So reading a case needs no write, no network, no program and no other folder."""

    async def work(client):
        listed = (await client.list_resources()).resources
        for item in listed:
            await client.read_resource(item.uri)
            for name in TOOLS:
                more = {"id": "ev-00001"} if name == "record" else {}
                await client.call_tool(name, {"case": item.name} | more)
        return len(listed)

    assert ask(guarded(), work) == len(IDS)


@pytest.mark.parametrize(
    "harm",
    [
        "open('labels/README.md')",
        "open('cases/case-001/impact.json')",
        "open('/etc/passwd')",
        "from pathlib import Path; list(Path('labels').iterdir())",
        "from pathlib import Path; os.open(Path('labels/README.md'), os.O_RDONLY)",
        "from pathlib import Path; Path('/tmp/rootcase-guard-test').touch()",
        "os.utime('cases/development')",  # Changes only the time of a folder.
        "os.chmod('cases/development', 0o755)",
        "os.listdir(os.path.expanduser('~'))",
        "open('answers/x', 'w')",
        "open('/tmp/rootcase-guard-test', 'w')",
        "os.listdir('labels')",
        "__import__('socket').create_connection(('127.0.0.1', 9))",
        "__import__('subprocess').run(['true'])",
        "os.remove('cases/none')",
    ],
)
def test_the_guard_itself_works(harm):
    done = subprocess.run(
        [sys.executable, "-c", GUARD + harm], cwd=ROOT, check=False, capture_output=True
    )
    assert done.returncode == 9
    assert b"GUARD " in done.stderr


def test_only_whole_sealed_cases_are_listed(tmp_path):
    shutil.copytree(DEVELOPMENT / ONE, tmp_path / "cases" / ONE)
    folder = tmp_path / "cases"
    shutil.copy(ROOT / "labels" / "development" / f"{OTHER}.json", folder)
    (folder / "case-empty").mkdir()
    (folder / "case-file").write_text("x")
    (folder / "notes").mkdir()
    shutil.copy(DEVELOPMENT / ONE / "manifest.json", folder / "notes")
    outside = tmp_path / "outside" / OTHER
    shutil.copytree(DEVELOPMENT / OTHER, outside)
    (folder / OTHER).symlink_to(outside)
    (folder / "case-line\nbreak").mkdir()
    shutil.copy(DEVELOPMENT / ONE / "manifest.json", folder / "case-line\nbreak")

    listed = ask(create_server(folder), lambda c: c.list_resources()).resources

    assert [item.name for item in listed] == [ONE]
    assert call(folder, "metrics", {"case": OTHER})[1]
    assert call(folder, "metrics", {"case": "notes"})[1]


@pytest.mark.parametrize("folder", ["labels", "answers", "docs", "cases/none"])
def test_it_does_not_start_on_a_folder_without_cases(folder, capsys):
    assert main([str(ROOT / folder)]) == 1
    output = capsys.readouterr()
    assert output.out == ""  # That is where an app expects only the protocol.
    assert "no sealed case" in output.err


def test_a_damaged_case_is_refused_and_the_others_still_work(tmp_path):
    for case_id in (ONE, OTHER):
        shutil.copytree(DEVELOPMENT / case_id, tmp_path / case_id)
    with (tmp_path / ONE / "evidence.jsonl").open("a") as file:
        file.write("{}\n")

    text, refused = call(tmp_path, "metrics", {"case": ONE})
    assert (text, refused) == ("This case is damaged and was not read.", True)
    assert not call(tmp_path, "metrics", {"case": OTHER})[1]


def test_many_cases_do_not_make_a_huge_answer(tmp_path):
    for number in range(400):
        folder = tmp_path / f"case-20260101-000000-{number:06}"
        folder.mkdir()
        shutil.copy(DEVELOPMENT / ONE / "manifest.json", folder)

    text, refused = call(tmp_path, "metrics", {"case": "x"})

    assert refused
    assert len(text.encode()) <= MAX_BYTES
    assert "[cut: " in text


# --- How it is started


def test_the_installed_command_works_from_anywhere_without_an_environment(tmp_path):
    """As Claude Desktop starts it: whole paths, another folder and no key."""
    before = checksum(DEVELOPMENT)
    server = StdioServerParameters(
        command=COMMAND,
        args=[str(DEVELOPMENT)],
        env={"PATH": "/usr/bin:/bin"},
        cwd=tmp_path,
    )

    async def work(client):
        names = [tool.name for tool in (await client.list_tools()).tools]
        return names, await client.call_tool("deployments", {"case": ONE})

    names, result = ask(server, work)

    assert names == list(TOOLS)
    case = load_case(DEVELOPMENT / ONE)
    assert text_of(result) == EvidenceTools(case).call("deployments", {}).text
    assert os.listdir(tmp_path) == []
    assert checksum(DEVELOPMENT) == before


@pytest.mark.parametrize("version", ["2024-11-05", "2025-06-18", "2025-11-25"])
def test_an_older_app_can_use_it_and_every_line_is_the_protocol(version):
    """Raw messages, without the library's own client."""
    about = {"protocolVersion": version, "capabilities": {}}
    about["clientInfo"] = {"name": "an app", "version": "1"}
    asked = {"name": "impact", "arguments": {"case": ONE}}
    messages = [
        {"id": 1, "method": "initialize", "params": about},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": asked},
        {"id": 4, "method": "tools/delete"},
    ]
    process = subprocess.Popen(
        [COMMAND, str(DEVELOPMENT)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    answers = {}
    for message in messages:
        process.stdin.write(json.dumps({"jsonrpc": "2.0"} | message) + "\n")
        process.stdin.flush()
        if "id" in message:
            answer = json.loads(process.stdout.readline())
            answers[answer["id"]] = answer
    rest, _ = process.communicate(timeout=10)  # It ends when the app is closed.

    assert (rest, process.returncode) == ("", 0)
    assert answers[1]["result"]["protocolVersion"] == version
    assert answers[1]["result"]["serverInfo"]["name"] == "rootcase-evidence"
    assert [tool["name"] for tool in answers[2]["result"]["tools"]] == list(TOOLS)
    assert "not_measured" in answers[3]["result"]["content"][0]["text"]
    assert "error" in answers[4]


def checksum(folder):
    files = sorted(path for path in folder.rglob("*") if path.is_file())
    return hashlib.sha256(b"".join(path.read_bytes() for path in files)).hexdigest()


def test_only_the_server_needs_the_mcp_library():
    """Replay, the rules and the tools work without it. CI installs them that way too."""
    found = find_forbidden_imports(ROOTCASE, {"mcp", "mcp_types"})
    assert found
    assert {line.split(":")[0] for line in found} == {"mcp_server.py"}
