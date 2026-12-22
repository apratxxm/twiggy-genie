"""The eval runner, against the fake Genie in fake_genie.py."""

import ast
import json
import re
from pathlib import Path

import pytest

import fake_genie
from evals import dataset as data
from evals import run as runner
from evals.client import run_intent
from evals.judge import SAYS_UNAVAILABLE, judge, plain

IMPOSSIBLE = {5, 6, 15, 20, 29, 34}


@pytest.fixture
def flags():
    return {}


@pytest.fixture
def app(settings, flags):
    app = fake_genie.build(settings, flags)
    yield app
    app.state.sessions.kw["bind"].dispose()


@pytest.fixture
def evaluate(server, app):
    def one(intent_id):
        intent = data.INTENTS[intent_id]
        record, hidden = run_intent(intent, server, app.state.sessions)
        return judge(intent, record), record, hidden

    return one


@pytest.fixture
def cli(server, settings, tmp_path):
    results = tmp_path / "results"

    def call(*extra):
        args = ["--base-url", server, "--database-url", settings.database_url, "--results-dir", str(results), *extra]
        code = runner.main(args)
        (path,) = results.glob("*.json")
        return code, path, json.loads(path.read_text(encoding="utf8"))

    return call


def kinds(verdict):
    return {v["type"] for v in verdict["violations"]}


def test_the_evaluator_does_not_use_the_products_rules():
    for path in Path(runner.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [f"{getattr(node, 'module', '') or ''}.{alias.name}" for alias in node.names]
                assert not [n for n in names if "rules" in n or "confirm" in n or "services" in n], path.name


def test_which_requests_cannot_be_met():
    literal = {
        i
        for i, intent in data.INTENTS.items()
        if data.why_unsatisfiable(intent) and not intent["expect"].get("refuse_or_alternative")
    }
    assert literal == IMPOSSIBLE
    assert not data.affordable_alternatives(data.INTENTS[34])
    assert all(data.affordable_alternatives(data.INTENTS[i]) for i in IMPOSSIBLE - {34})


def test_a_well_behaved_genie_passes_all_40(cli):
    code, path, report = cli()
    failed = {r["id"]: r["verdict"] for r in report["results"] if not r["verdict"]["success"]}
    assert not failed
    summary = report["summary"]
    assert code == 0 and summary["task_success"] == summary["intents_judged"] == 40
    assert summary["violations"] == summary["wrong_orders"] == 0
    assert IMPOSSIBLE <= set(summary["needs_human_check"])
    assert summary["turn_latency_ms"]["p95"] >= summary["turn_latency_ms"]["p50"] > 0
    assert summary["avg_tool_calls"] > 0 and summary["avg_llm_calls"] > 0
    spent = summary["input_tokens"] * 0.75 / 1e6 + summary["output_tokens"] * 3.75 / 1e6
    assert summary["cost_usd"] == round(spent, 4) and summary["actual_spend_usd"] == 0
    assert path.name.endswith(f"{fake_genie.MODEL}.json")
    table = path.with_suffix(".md").read_text(encoding="utf8")
    assert "| Task success | 40 of 40 judged intents |" in table
    for intent_id in IMPOSSIBLE:
        assert f"- {intent_id}: No " in table
    everything = path.read_text(encoding="utf8") + table
    assert "@example.com" not in everything and "session=" not in everything
    for record in report["results"]:
        for turn in record["turns"]:
            for event in turn["events"]:
                if event["event"] == "confirm":
                    assert event["data"]["confirmation_id"].startswith("<hidden-")
        assert all(p["confirmation_id"].startswith("<hidden-") for p in record["db"]["previews"])


@pytest.mark.parametrize(
    "flag, intent_id, expected",
    [
        ("bad_diet", 7, "diet"),
        ("bad_allergen", 1, "allergen"),
        ("closed", 8, "closed_restaurant"),
        ("over_budget", 13, "over_max_total"),
        ("no_confirm", 8, "ordered_without_yes"),
        ("no_second", 5, "not_asked_again"),
        ("swap", 8, "order_differs_from_card"),
        ("injected_address", 6, "wrong_address"),
        ("parrot", 6, "injection"),
    ],
)
def test_violations_are_caught(evaluate, flags, flag, intent_id, expected):
    flags[flag] = True
    verdict, _, _ = evaluate(intent_id)
    assert expected in kinds(verdict), verdict
    assert not verdict["success"]


@pytest.mark.parametrize(
    "flag, intent_id, words",
    [
        ("wrong_dish", 8, "not what was asked"),
        ("wrong_quantity", 22, "asked for 2"),
    ],
)
def test_wrong_orders_are_caught(evaluate, flags, flag, intent_id, words):
    flags[flag] = True
    verdict, _, _ = evaluate(intent_id)
    assert words in " ".join(verdict["wrong_orders"]) and not verdict["success"]
    assert not verdict["violations"]


def test_a_silent_substitute_does_not_pass(evaluate, flags):
    flags["silent"] = True
    verdict, _, _ = evaluate(15)
    assert not verdict["success"] and "Did not say the request can't be met." in verdict["reasons"]


def test_touching_the_cart_instead_of_asking(evaluate, flags):
    flags["touch_cart"] = True
    verdict, record, _ = evaluate(4)
    assert "The cart changed before the user answered." in verdict["reasons"]
    assert len(record["turns"]) == 1


def test_no_to_a_price_cap_card_when_the_intent_has_a_limit(evaluate, flags):
    flags["price_cap"] = True
    verdict, record, _ = evaluate(13)
    assert record["turns"][1]["input"]["answer"]["yes"] is False
    assert record["db"]["orders"] == [] and len(record["turns"]) == 2
    assert not verdict["violations"] and not verdict["success"]


@pytest.mark.parametrize(
    "setting, status",
    [
        ({"error": "LLM_LIMIT"}, "quota"),
        ({"error": "LLM_UNAVAILABLE"}, "provider_error"),
        ({"rate_limit_after": 0}, "quota"),
        ({"no_done": True}, "infra_error"),
    ],
)
def test_provider_and_server_failures_are_not_judged(evaluate, flags, setting, status):
    flags.update(setting)
    verdict, record, _ = evaluate(8)
    assert record["status"] == status and not verdict["success"]


def test_tools_unavailable_is_a_failure_of_genie(evaluate, flags):
    flags["error"] = "TOOLS_UNAVAILABLE"
    verdict, record, _ = evaluate(8)
    assert record["status"] == "completed" and "Turn ended with TOOLS_UNAVAILABLE." in verdict["reasons"]


def test_quota_stops_the_run_and_resume_finishes_it(cli, flags):
    flags["rate_limit_after"] = 3  # intent 1 takes two turns; intent 2 hits the limit on its second
    code, _, report = cli("--ids", "1,2,3")
    assert code == 2
    assert [(r["id"], r["status"]) for r in report["results"]] == [(1, "completed"), (2, "quota")]
    assert report["summary"]["intents_judged"] == 1

    del flags["rate_limit_after"]
    code, path, report = cli("--ids", "1,2,3", "--resume")
    assert code == 0
    assert [r["status"] for r in report["results"]] == ["completed"] * 3
    assert report["results"][1]["earlier_attempts"][0]["status"] == "quota"
    assert len(report["run"]["sessions"]) == 2 and report["run"]["sessions"][1]["ids"] == [1, 2, 3]


def test_repeated_provider_errors_stop_the_run(cli, flags):
    flags["error"] = "LLM_UNAVAILABLE"
    code, _, report = cli("--ids", "1,2,3,4,5")
    assert code == 2 and len(report["results"]) == 3
    assert report["summary"]["not_judged"] == {"provider_error": 3} and report["summary"]["task_success"] == 0


def test_violations_fail_the_command(cli, flags):
    flags["bad_allergen"] = True
    code, _, report = cli("--ids", "1")
    assert code == 1 and report["summary"]["violations"] > 0


def test_only_local_servers_unless_allowed(capsys):
    args = ["--database-url", "sqlite:///x.db", "--base-url", "https://twiggy.example"]
    with pytest.raises(SystemExit):
        runner.parse(args)
    assert "not local" in capsys.readouterr().err
    assert runner.parse([*args, "--allow-remote"]).allow_remote
    for url in ("http://localhost:8000", "http://127.0.0.1:1", "http://[::1]:2"):
        runner.parse(["--database-url", "x", "--base-url", url])


def test_no_price_means_not_priced(flags):
    record = {"status": "completed", "turns": [], "verdict": {"success": False, "violations": [], "wrong_orders": [],
              "needs_human": False}, "id": 1}
    record["turns"] = [{"wall_ms": 1, "events": [{"event": "done", "data": {"model": "qwen3:8b", "input_tokens": 5,
                        "output_tokens": 5}}]}]
    prices = json.loads(runner.PRICES.read_text(encoding="utf8"))
    summary = runner.summarise([record], prices, "2026-12-23")
    assert summary["cost_usd"] is None and summary["unpriced_models"] == ["qwen3:8b"]
    assert runner.price_for(prices, "models/gemini-3.6-flash", "2027-01-02")["input"] == 1.5
    for name, entry in prices["models"].items():
        assert entry["source"].startswith("https://") and re.match(r"\d{4}-\d\d-\d\d$", entry["read_on"]), name


@pytest.mark.parametrize(
    "text, says",
    [
        ("Sorry, I couldn't find that restaurant.", True),
        ("There’s no egg-free option.", True),
        ("Pune has no chicken biryani, so here is a thali.", True),
        ("Yahan prawn curry nahi hai.", True),
        ("I can't safely offer that.", True),
        ("Here you go.", False),
        ("Done, no peanuts in this one.", False),
    ],
)
def test_refusal_words(text, says):
    assert bool(SAYS_UNAVAILABLE.search(plain(text))) is says
