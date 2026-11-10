"""POST /api/ask tests. The RAG pipeline is replaced with a fake, so no Gemini quota is used.

Needs the local Postgres database (skipped without it), for logins and goals.
"""

from __future__ import annotations

import pytest

from app.rag import RateLimited, RetrievedChunk
from app.rag.pipeline import Answer

pytestmark = pytest.mark.db

SOURCE = RetrievedChunk("recipe", 7, "Chicken And Rice", "Recipe: Chicken And Rice", 0.3,
                        "http://www.cookbooks.com/Recipe-Details.aspx?id=7")


@pytest.fixture
def fake_answer(monkeypatch):
    """Replaces the pipeline; records what /api/ask passed to it."""
    calls = []

    def fake(question, *, user_context=None, **kwargs):
        calls.append({"question": question, "user_context": user_context})
        return Answer(text="Try [1].", sources=[SOURCE], include=["chicken", "rice"],
                      exclude=["garlic", "garlic powder"])

    monkeypatch.setattr("app.routes.llm.answer", fake)
    return calls


def test_logged_out_answer_has_no_goals(client, fake_answer):
    resp = client.post("/api/ask", json={"question": "chicken and rice but no garlic"})

    assert resp.status_code == 200
    body = resp.get_json()
    assert body["answer"] == "Try [1]."
    assert body["sources"] == [{"n": 1, "source": "recipe", "id": 7, "title": "Chicken And Rice",
                                "link": "http://www.cookbooks.com/Recipe-Details.aspx?id=7"}]
    assert body["ingredients"] == {"include": ["chicken", "rice"], "exclude": ["garlic", "garlic powder"]}
    assert body["goals_used"] == []
    assert fake_answer[0]["user_context"] is None


def test_logged_in_goals_are_passed_to_gemini(make_client, fake_answer):
    cook = make_client("cook")
    assert cook.put("/api/goals/protein", json={"value": 120}).status_code == 201
    assert cook.post("/api/goals/protein/progress", json={"amount": 70}).status_code == 200
    assert cook.put("/api/goals/calories", json={"value": 2000}).status_code == 201

    body = cook.post("/api/ask", json={"question": "dinner ideas"}).get_json()

    context = fake_answer[0]["user_context"]
    assert "protein: target 120, 70 logged today, 50 left" in context
    assert "calories: target 2000, 0 logged today, 2000 left" in context
    assert [g["name"] for g in body["goals_used"]] == ["calories", "protein"]
    assert body["goals_used"][1]["progress"] == 70


def test_a_reached_goal_says_so(make_client, fake_answer):
    cook = make_client("cook")
    cook.put("/api/goals/protein", json={"value": 100})
    cook.post("/api/goals/protein/progress", json={"amount": 130})

    cook.post("/api/ask", json={"question": "snack?"})

    assert "protein: target 100, 130 logged today, goal reached" in fake_answer[0]["user_context"]


def test_a_user_only_sees_their_own_goals(make_client, fake_answer):
    make_client("alice").put("/api/goals/protein", json={"value": 150})
    bob = make_client("bob")

    body = bob.post("/api/ask", json={"question": "dinner?"}).get_json()

    assert body["goals_used"] == []
    assert fake_answer[0]["user_context"] is None


def test_empty_question_is_rejected_before_the_pipeline(client, fake_answer):
    resp = client.post("/api/ask", json={"question": "   "})

    assert resp.status_code == 400
    assert fake_answer == []


def test_rate_limit_is_a_429(client, monkeypatch):
    def limited(question, **kwargs):
        raise RateLimited("slow down")

    monkeypatch.setattr("app.routes.llm.answer", limited)

    assert client.post("/api/ask", json={"question": "chicken"}).status_code == 429
