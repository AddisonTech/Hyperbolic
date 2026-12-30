"""Lane 4's real caller. Its file is never started as a process here. Its own code runs in the test's process with a
made up key, and the place where the HTTP package would connect is replaced by one that keeps the bytes and gives a made
up answer. So the package's own handling of retries, redirects, proxies and headers is part of what is tested."""

import ast
import datetime
import io
import json
import os
import socket
import ssl
import sys
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

pytest.importorskip("requests")
import certifi  # noqa: E402
import urllib3.connection  # noqa: E402

import lane4_advisor as adv  # noqa: E402
import lane4_caller as caller  # noqa: E402
import lane4_launcher  # noqa: E402
import lane4_pipes as pipes  # noqa: E402
import lane4_settings as settings  # noqa: E402
import lane4_spending as sp  # noqa: E402
from annex96_lane4_fakes import patch_the_harness  # noqa: E402

KEY = "HYPERBOLIC_ANTHROPIC_KEY"
MADE_UP_KEY = "made-up-key-for-the-tests-0123456789"
SOURCE = (ROOT / "annex96" / "lane4_caller.py").read_text(encoding="utf-8")
PROMPT, BLOCK = "A made up prompt. \u00e9\n", '{\n"made":"up"\n}\n' + " " * 1000
GOOD = '{"branch": 5, "reason": "a warm day"}'
OK = {"http_status": 200, "failure": None}


def nothing(status, failure):
    return {"reply": None, "usage": None, "stop_reason": None, "http_status": status, "failure": failure}


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    patch_the_harness(monkeypatch)
    monkeypatch.setattr(caller, "today", lambda: datetime.date(2027, 1, 1))


class Wire:
    """In place of the network: one made up answer for every connection, and all that was sent."""

    def __init__(self, status=200, body=b"", headers=(), error=None, when="connect", missing=0):
        self.status, self.body, self.headers, self.error, self.when = status, body, headers, error, when
        self.missing = missing  # bytes that are promised and never come
        self.connections, self.sent = [], []

    def connect(self, connection):
        self.connections.append({"host": connection.host, "port": connection.port, "proxy": connection.proxy,
                                 "certificates": connection.cert_reqs, "ca": connection.ca_certs,
                                 "timeout": connection.timeout})
        self.sent.append(b"")
        if self.error and self.when == "connect":
            raise self.error
        connection.sock, connection.is_verified = self, connection.cert_reqs == "CERT_REQUIRED"

    def sendall(self, data):
        self.sent[-1] += bytes(data)

    def makefile(self, *args, **kwargs):
        if self.error:
            raise self.error
        head = [f"HTTP/1.1 {self.status} Made up", f"Content-Length: {len(self.body) + self.missing}", "request-id: req_made_up",
                *self.headers]
        return io.BytesIO("\r\n".join(head).encode() + b"\r\n\r\n" + self.body)

    def settimeout(self, seconds):
        pass

    def close(self):
        pass


def request(prompt=PROMPT, block=BLOCK, model=caller.MODEL_SETTINGS):
    return adv.request(adv.Prompt(1, prompt), block.encode("ascii"), model)


def run(monkeypatch, wire, sent=None):
    """The caller's main() with these bytes on its standard input: the exit code and what it wrote."""
    with monkeypatch.context() as patch:
        patch.setenv(KEY, MADE_UP_KEY)
        patch.setattr(urllib3.connection.HTTPSConnection, "connect", lambda self: wire.connect(self))
        patch.setattr(urllib3.connection.HTTPConnection, "connect", lambda self: pytest.fail("not over TLS"))
        patch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(request() if sent is None else sent)))
        out, error = io.StringIO(), io.StringIO()
        patch.setattr(sys, "stdout", out)
        patch.setattr(sys, "stderr", error)
        code = caller.main()
    assert MADE_UP_KEY not in out.getvalue() + error.getvalue() and error.getvalue() == ""
    return code, out.getvalue()


def message(content, stop="end_turn", usage={"input_tokens": 900, "output_tokens": 700}, **more):
    said = {"id": "msg_made_up", "type": "message", "role": "assistant", "model": "claude-opus-5-6",
            "content": content, "stop_reason": stop, **more}
    return json.dumps(said if usage is None else {**said, "usage": usage}).encode()


def text(*parts):
    return [{"type": "text", "text": part} for part in parts]


THINKING = {"type": "thinking", "thinking": "SECRET THOUGHTS", "signature": "made up"}
COUNTED = {"tokens_in": 900, "tokens_out": 700}
MAXIMUM = float(settings.MAXIMUM)
ERROR = json.dumps({"type": "error", "error": {"type": "made_up", "message": "ERROR BODY"}, "request_id": "r"}).encode()

# name: the made up answer, what the caller returns, what the run makes of it, and what the attempt is charged
CASES = {
    "a good answer": (
        Wire(body=message([THINKING, *text(GOOD)])), {"reply": GOOD, "usage": COUNTED, "stop_reason": "end_turn", **OK},
        None, 0.0176),
    "text in several blocks": (
        Wire(body=message([*text(GOOD[:9]), THINKING, *text(GOOD[9:])])),
        {"reply": GOOD, "usage": COUNTED, "stop_reason": "end_turn", **OK}, None, 0.0176),
    "a body that is not JSON": (Wire(body=b"<html>ERROR BODY</html>"), nothing(200, "unreadable_response"), adv.NO_REPLY, MAXIMUM),
    "a body that is no object": (Wire(body=b"[1]"), nothing(200, "unreadable_response"), adv.NO_REPLY, MAXIMUM),
    "a body that is not text": (Wire(body=b"\xff\xfe\x00{"), nothing(200, "unreadable_response"), adv.NO_REPLY, MAXIMUM),
    "401": (Wire(401, ERROR), nothing(401, "other"), adv.NO_REPLY, MAXIMUM),
    "429": (Wire(429, ERROR, ["Retry-After: 0"]), nothing(429, "other"), adv.NO_REPLY, MAXIMUM),
    "500": (Wire(500, ERROR), nothing(500, "other"), adv.NO_REPLY, MAXIMUM),
    "503 with a time to retry": (Wire(503, ERROR, ["Retry-After: 0"]), nothing(503, "other"), adv.NO_REPLY, MAXIMUM),
    "201 with a good body": (Wire(201, message(text(GOOD))), nothing(201, "other"), adv.NO_REPLY, MAXIMUM),
    "a timeout": (Wire(error=socket.timeout(MADE_UP_KEY), when="answer"), nothing(None, "no_response_timeout"), adv.NO_REPLY, MAXIMUM),
    "a connection error": (Wire(error=ConnectionRefusedError(MADE_UP_KEY)), nothing(None, "connection_failed"), adv.NO_REPLY, MAXIMUM),
    "a connection that is cut": (
        Wire(error=ConnectionResetError(MADE_UP_KEY), when="answer"), nothing(None, "connection_failed"), adv.NO_REPLY, MAXIMUM),
    "a redirect": (Wire(307, ERROR, ["Location: https://example.invalid/v1/messages"]), nothing(307, "other"), adv.NO_REPLY, MAXIMUM),
    "a redirect to itself": (Wire(302, ERROR, [f"Location: {caller.ADDRESS}"]), nothing(302, "other"), adv.NO_REPLY, MAXIMUM),
    "cut off at the limit and valid": (
        Wire(body=message(text(GOOD), "max_tokens", {"input_tokens": 900, "output_tokens": 2800})),
        {"reply": GOOD, "usage": {"tokens_in": 900, "tokens_out": 2800}, "stop_reason": "max_tokens", **OK}, None, 0.0596),
    "cut off at the limit and invalid": (
        Wire(body=message(text(GOOD[:20]), "max_tokens", {"input_tokens": 900, "output_tokens": 2800})),
        {"reply": GOOD[:20], "usage": {"tokens_in": 900, "tokens_out": 2800}, "stop_reason": "max_tokens", **OK},
        adv.INVALID, 0.0596),
    "no text block": (
        Wire(body=message([THINKING], "max_tokens", {"input_tokens": 900, "output_tokens": 2800})),
        {"reply": None, "usage": {"tokens_in": 900, "tokens_out": 2800}, "stop_reason": "max_tokens", **OK},
        adv.NO_REPLY, 0.0596),
    "a refusal": (
        Wire(body=message([], "refusal", stop_details={"category": "SECRET"})),
        {"reply": None, "usage": COUNTED, "stop_reason": "refusal", **OK}, adv.NO_REPLY, 0.0176),
    "no usage": (
        Wire(body=message(text(GOOD), usage=None)), {"reply": GOOD, "usage": None, "stop_reason": "end_turn", **OK},
        None, MAXIMUM),
    "usage that is no count": (
        Wire(body=message(text(GOOD), usage={"input_tokens": 900, "output_tokens": "700"})),
        {"reply": GOOD, "usage": None, "stop_reason": "end_turn", **OK}, None, MAXIMUM),
    "input tokens in a cache": (
        Wire(body=message(text(GOOD), usage={"input_tokens": 100, "output_tokens": 700,
                                             "cache_creation_input_tokens": 500, "cache_read_input_tokens": 300})),
        {"reply": GOOD, "usage": COUNTED, "stop_reason": "end_turn", **OK}, None, 0.0176),
    "no input tokens in a cache": (
        Wire(body=message(text(GOOD), usage={"input_tokens": 900, "output_tokens": 700,
                                             "cache_creation_input_tokens": None, "cache_read_input_tokens": 0})),
        {"reply": GOOD, "usage": COUNTED, "stop_reason": "end_turn", **OK}, None, 0.0176),
    "usage above the maximum": (
        Wire(body=message(text(GOOD), usage={"input_tokens": 900, "output_tokens": 5400})),
        {"reply": GOOD, "usage": {"tokens_in": 900, "tokens_out": 5400}, "stop_reason": "end_turn", **OK}, None, 0.1116),
    "a stop reason that is no text": (
        Wire(body=message(text(GOOD), 7)), {"reply": GOOD, "usage": COUNTED, "stop_reason": None, **OK}, None, 0.0176),
}


def fresh(name):
    wire, *rest = CASES[name]
    return (Wire(wire.status, wire.body, wire.headers, wire.error, wire.when), *rest)


def parts(sent):
    head, body = sent.split(b"\r\n\r\n", 1)
    first, *headers = head.decode("ascii").split("\r\n")
    return first, dict(h.split(": ", 1) for h in headers), body


@pytest.mark.parametrize("name", CASES)
def test_whatever_comes_back_there_was_exactly_one_request_and_it_was_the_registered_one(monkeypatch, name):
    wire, returned, _, _ = fresh(name)
    code, out = run(monkeypatch, wire)
    assert code == 0 and json.loads(out) == returned
    for hidden in ("SECRET", "ERROR BODY", "req_made_up", "msg_made_up", "signature"):
        assert hidden not in out
    assert wire.connections == [{"host": "api.anthropic.com", "port": 443, "proxy": None, "certificates": "CERT_REQUIRED",
                                 "ca": certifi.where(), "timeout": 120}]
    if name == "a connection error":
        assert wire.sent == [b""]
        return
    assert len(wire.sent) == 1 and wire.sent[0].count(b"POST ") == 1
    first, headers, body = parts(wire.sent[0])
    assert first == "POST /v1/messages HTTP/1.1"
    own = {"x-api-key": MADE_UP_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    of_the_package = {"Host": "api.anthropic.com", "Content-Length": str(len(body)), "Accept-Encoding": "identity",
                      "User-Agent": f"python-urllib3/{urllib3.__version__}"}
    assert headers == {**own, **of_the_package}
    assert json.loads(body) == {
        "model": "claude-opus-5-6", "max_tokens": 2800, "output_config": {"effort": "medium"}, "system": PROMPT,
        "messages": [{"role": "user", "content": BLOCK}]}


@pytest.mark.parametrize("name", CASES)
def test_what_the_run_makes_of_it_and_what_it_is_charged(tmp_path, monkeypatch, name):
    wire, _, problem, charged = fresh(name)

    class InThisProcess:
        """In place of the launcher: the caller's main() for every attempt."""

        def attempt(self, sent, limit):
            code, out = run(monkeypatch, wire, sent)
            return pipes.Message(pipes.REPLY, 1, code, out.encode())

    own = sp.Purse(tmp_path / "ledger.jsonl", settings.MAXIMUM, settings.PRICE_IN, settings.PRICE_OUT, stand_in=True)
    own.begin("development", 1, "a")
    own.next_call()
    size = len(PROMPT.encode()) + len(BLOCK)
    ticket = own.attempt(1, False, size)
    answer = adv.ask(InThisProcess(), request(), 120)
    assert float(own.settle(ticket, answer.usage)) == charged
    found = answer.problem
    if found is None:
        try:
            assert adv.check_reply(answer.reply) == (5, "a warm day")
        except adv.InvalidReply:
            found = adv.INVALID
    assert found == problem
    assert bool(own.tripped) == (name == "usage above the maximum")
    assert own.propose(True, size).fits != bool(own.tripped)


# The status and the kind of failure

def error_body(kind, **more):
    return json.dumps({"type": "error", "error": {"type": kind, "message": f"SECRET {MADE_UP_KEY}"},
                       "request_id": "req_made_up", **more}).encode()


PROVIDERS = {"invalid_request_error": 400, "authentication_error": 401, "billing_error": 402, "permission_error": 403,
             "not_found_error": 404, "conflict_error": 409, "request_too_large": 413, "rate_limit_error": 429,
             "api_error": 500, "timeout_error": 504, "overloaded_error": 529}
OWN = ("no_response_timeout", "connection_failed", "tls_failed", "unreadable_response", "other")
POOL = urllib3.connection.HTTPSConnection("api.anthropic.com")


def word_for_the_systems_timeout(of_the_sockets, of_the_system):
    """The system's own timeout is a timeout for the HTTP package only if Python has one class for both, which it does
    from 3.10 on. Which word it is depends on nothing else."""
    return "no_response_timeout" if of_the_sockets is of_the_system else "connection_failed"


FAILURES = {
    **{f"the provider says {word}": (lambda word=word, status=status: Wire(status, error_body(word)), status, word)
       for word, status in PROVIDERS.items()},
    "the provider's word comes with another status": (lambda: Wire(500, error_body("overloaded_error")), 500,
                                                      "overloaded_error"),
    "an error that comes with status 200": (lambda: Wire(200, error_body("api_error")), 200, "api_error"),
    **{f"the provider uses the caller's own {word}": (lambda word=word: Wire(400, error_body(word)), 400, "other")
       for word in OWN},
    "a type that is not on the list": (lambda: Wire(418, error_body("SECRET_new_error")), 418, "other"),
    "a type that is no text": (lambda: Wire(400, error_body(["api_error"])), 400, "other"),
    "an error without a type": (lambda: Wire(400, b'{"type":"error","error":"SECRET"}'), 400, "other"),
    "an object that is no error": (lambda: Wire(400, b'{"SECRET":1}'), 400, "other"),
    "an error page": (lambda: Wire(502, b"<html>SECRET</html>"), 502, "unreadable_response"),
    "an answer without content": (lambda: Wire(200, b'{"type":"message"}'), 200, "unreadable_response"),
    "an answer that breaks off": (lambda: Wire(200, message(text(GOOD)), missing=9), 200, "unreadable_response"),
    "an error that breaks off": (lambda: Wire(529, error_body("overloaded_error"), missing=9), 529,
                                 "unreadable_response"),
    "no connection in time": (lambda: Wire(error=urllib3.exceptions.ConnectTimeoutError(POOL, MADE_UP_KEY)), None,
                              "no_response_timeout"),
    "no answer in time": (lambda: Wire(error=socket.timeout(MADE_UP_KEY), when="answer"), None, "no_response_timeout"),
    "the system gives the connection up": (lambda: Wire(error=TimeoutError(MADE_UP_KEY), when="answer"), None,
                                           word_for_the_systems_timeout(socket.timeout, TimeoutError)),
    "no such host": (lambda: Wire(error=urllib3.exceptions.NewConnectionError(POOL, MADE_UP_KEY)), None,
                     "connection_failed"),
    "a certificate that is refused": (lambda: Wire(error=ssl.SSLCertVerificationError(MADE_UP_KEY)), None, "tls_failed"),
    "an error of another kind": (lambda: Wire(error=RuntimeError(MADE_UP_KEY)), None, "other"),
}


def test_what_the_table_expects_for_the_systems_own_timeout_is_one_word_and_depends_on_python_alone():
    class Another(OSError):
        pass

    assert word_for_the_systems_timeout(TimeoutError, TimeoutError) == "no_response_timeout"
    assert word_for_the_systems_timeout(Another, TimeoutError) == "connection_failed"
    assert (socket.timeout is TimeoutError) == (sys.version_info >= (3, 10))
    assert "from 3.10 on" in " ".join(SOURCE.lower().split())


@pytest.mark.parametrize("name", FAILURES)
def test_every_failure_has_its_status_and_one_word_from_the_list_and_no_text(monkeypatch, name):
    wire, status, word = FAILURES[name]
    wire = wire()
    code, out = run(monkeypatch, wire)  # which also looks for the key in both outputs
    assert code == 0 and json.loads(out) == nothing(status, word) and len(wire.connections) == 1
    assert "SECRET" not in out and "req_made_up" not in out


def test_the_table_above_has_all_sixteen_words_and_the_lists_are_the_registered_ones():
    assert {word for _, _, word in FAILURES.values()} == {*PROVIDERS, *OWN} == set(settings.FAILURES)
    assert caller.PROVIDER_FAILURES == tuple(PROVIDERS) and caller.OWN_FAILURES == OWN
    assert settings.FAILURES == caller.PROVIDER_FAILURES + caller.OWN_FAILURES and len(settings.FAILURES) == 16
    registered = (ROOT / "annex96" / "PREREG.md").read_text(encoding="utf-8")
    assert all(f"`{word}`" in registered for word in settings.FAILURES)


# What it checks before anything is sent

def first_line(**changes):
    first = {"model_settings": caller.MODEL_SETTINGS, "prompt_bytes": 3, "input_bytes": 2, **changes}
    return json.dumps({k: v for k, v in first.items() if v != "left out"}).encode() + b"\n"


def with_settings(**changes):
    return first_line(model_settings={**caller.MODEL_SETTINGS, **changes})


INFERENCE = caller.MODEL_SETTINGS["inference"]
WRONG = {
    "nothing": b"", "no line break": first_line().rstrip(), "not JSON": b"{\nabcde", "not an object": b"[1,2,3]\nabcde",
    "a field missing": first_line(input_bytes="left out") + b"abcde",
    "a field more": first_line(history=1) + b"abcde",
    "a field twice": b'{"prompt_bytes":3,' + first_line()[1:] + b"abcde",
    "a negative length": first_line(prompt_bytes=-1, input_bytes=6) + b"abcde",
    "a length with a point": first_line(prompt_bytes=3.0) + b"abcde",
    "a length that is true": first_line(prompt_bytes=True) + b"abc",
    "a length as text": first_line(prompt_bytes="3") + b"abcde", "no length": first_line(prompt_bytes=None) + b"abcde",
    "fewer bytes than said": first_line() + b"abcd", "bytes left over": first_line() + b"abcdef",
    "a prompt that is not UTF-8": first_line() + b"ab\xffde", "an input that is not ASCII": first_line() + b"abc\xc3\xa9",
    "too many bytes": first_line(prompt_bytes=12_000, input_bytes=1_001) + b"a" * 13_001,
    "a first line that is not ASCII": b"\xc3\xa9" + first_line() + b"abcde",
    "a first line without an end to it": b"[" * 200_000 + b"\nabcde",
    "another model": with_settings(model="claude-opus-5-5") + b"abcde",
    "the stand in's settings": first_line(model_settings={"model": "stand_in_not_a_model", "inference": {}}) + b"abcde",
    "a higher output limit": with_settings(inference={**INFERENCE, "max_tokens": 2801}) + b"abcde",
    "an output limit with a point": with_settings(inference={**INFERENCE, "max_tokens": 2800.0}) + b"abcde",
    "another effort": with_settings(inference={**INFERENCE, "effort": "high"}) + b"abcde",
    "one more setting": with_settings(inference={**INFERENCE, "temperature": 0}) + b"abcde",
    "a setting more beside them": with_settings(tools=[]) + b"abcde",
    "no settings": first_line(model_settings=None) + b"abcde",
}


@pytest.mark.parametrize("name", WRONG)
def test_nothing_is_sent_when_a_check_fails(monkeypatch, name):
    wire = Wire(body=message(text(GOOD)))
    monkeypatch.setattr(caller, "send", lambda *a: pytest.fail("it got to the sending function"))
    assert run(monkeypatch, wire, WRONG[name]) == (2, "") and wire.connections == []


def test_what_is_at_the_limit_is_sent(monkeypatch):
    wire = Wire(body=message(text(GOOD)))
    assert run(monkeypatch, wire, first_line() + b"abcde")[0] == 0
    assert run(monkeypatch, wire, first_line(prompt_bytes=12_000, input_bytes=1_000) + b"a" * 13_000)[0] == 0
    assert len(wire.connections) == 2


def test_nothing_is_sent_without_a_key_or_before_2027(monkeypatch):
    monkeypatch.setattr(caller, "send", lambda *a: pytest.fail("it got to the sending function"))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(request())))
    assert caller.main() == 2
    monkeypatch.setattr(caller, "today", lambda: datetime.date(2026, 12, 31))
    assert run(monkeypatch, Wire()) == (2, "")


def test_a_key_that_no_header_can_carry_is_in_no_error(monkeypatch, capfd):
    wire = Wire(body=message(text(GOOD)))
    with monkeypatch.context() as patch:
        patch.setattr(sys.modules[__name__], "MADE_UP_KEY", MADE_UP_KEY + "\n")
        code, out = run(monkeypatch, wire)
    assert code == 0 and json.loads(out) == nothing(None, "other") and wire.sent in ([], [b""])
    assert capfd.readouterr() == ("", "")


# What the environment can not change

def test_no_proxy_no_netrc_and_no_certificates_from_the_environment(tmp_path, monkeypatch):
    netrc = tmp_path / "netrc"
    netrc.write_text("machine api.anthropic.com login somebody password something\n")
    for name, value in {"HTTPS_PROXY": "http://proxy.invalid:1", "HTTP_PROXY": "http://proxy.invalid:1",
                        "ALL_PROXY": "http://proxy.invalid:1", "NETRC": str(netrc),
                        "REQUESTS_CA_BUNDLE": str(netrc), "CURL_CA_BUNDLE": str(netrc)}.items():
        monkeypatch.setenv(name, value)
    wire = Wire(body=message(text(GOOD)))
    assert run(monkeypatch, wire)[0] == 0
    assert wire.connections[0]["host"] == "api.anthropic.com" and wire.connections[0]["proxy"] is None
    assert wire.connections[0]["ca"] == certifi.where()
    assert not {"authorization", "proxy-authorization"} & {h.lower() for h in parts(wire.sent[0])[1]}


def test_only_the_key_is_read_from_the_environment_while_it_runs(monkeypatch):
    read = []

    class Watched(dict):
        def __getitem__(self, name):
            read.append(name)
            return super().__getitem__(name)

        def get(self, name, default=None):
            read.append(name)
            return super().get(name, default)

        def __contains__(self, name):
            read.append(name)
            return super().__contains__(name)

        def __iter__(self):
            read.append("all of it")
            return super().__iter__()

    with monkeypatch.context() as patch:
        wire = Wire(body=message(text(GOOD)))
        patch.setattr(urllib3.connection.HTTPSConnection, "connect", lambda self: wire.connect(self))
        patch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(request())))
        patch.setattr(sys, "stdout", io.StringIO())
        patch.setattr(os, "environ", Watched({KEY: MADE_UP_KEY, "HTTPS_PROXY": "http://proxy.invalid:1"}))
        assert caller.main() == 0
    assert read == [KEY] and len(wire.connections) == 1


# Its own file

def test_the_file_opens_nothing_reads_only_the_key_and_imports_nothing_of_the_runs():
    tree = ast.parse(SOURCE)
    imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {
        n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported == {"datetime", "json", "os", "sys", "requests", "requests.adapters"}
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree)
                                                                      if isinstance(n, ast.Attribute)}
    assert not used & {"open", "getenv", "putenv", "eval", "exec", "compile", "__import__", "socket", "print", "stderr",
                       "Path", "argv", "path", "system", "popen", "logging", "traceback", "format_exc", "globals"}
    of_os = [ast.unparse(n) for n in ast.walk(tree) if isinstance(n, ast.Call) and "os." in ast.unparse(n.func)]
    assert of_os == ["os.environ.get(KEY)"] and SOURCE.count("os.") == SOURCE.count("os.environ.get(KEY)") == 1
    assert SOURCE.count("sys.stdout") == 1 and "sys.stdout.write(json.dumps(found))" in SOURCE


def test_the_file_has_one_address_and_one_place_that_sends():
    tree = ast.parse(SOURCE)
    addresses = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and "://" in str(n.value)]
    assert sorted(addresses) == ["https://", "https://api.anthropic.com/v1/messages"]  # the first is the adapter's
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    sends = [n for n in calls if isinstance(n.func, ast.Attribute) and n.func.attr in (
        "post", "get", "request", "send", "put", "patch", "delete", "head", "options") and ast.unparse(n.func)
             not in ("os.environ.get", "said.get", "usage.get", "b.get", "error.get")]
    assert [ast.unparse(n.func) for n in sends] == ["session.post"]
    how = {k.arg: ast.unparse(k.value) for k in sends[0].keywords}
    assert ast.unparse(sends[0].args[0]) == "ADDRESS" and how["verify"] == "True" and how["allow_redirects"] == "False"
    assert set(how) == {"data", "timeout", "verify", "allow_redirects", "stream", "headers"}
    assert "session.trust_env = False" in SOURCE and "HTTPAdapter(max_retries=0)" in SOURCE
    assert not [n for n in ast.walk(tree) if isinstance(n, (ast.While, ast.AsyncFor))]


def test_its_own_copies_are_the_runs_values():
    assert json.dumps(caller.MODEL_SETTINGS) == json.dumps(settings.MODEL_SETTINGS)
    assert caller.INPUT_LIMIT == settings.INPUT_LIMIT == 13_000
    assert caller.KEY == lane4_launcher.KEY == KEY
    assert caller.FIRST_PAID_DAY == lane4_launcher.FIRST_PAID_DAY == sp.FIRST_PAID_DAY == datetime.date(2027, 1, 1)
    assert caller.PATIENCE >= adv.TIME_LIMIT and settings.MAXIMUM == Fraction(108, 1000)
