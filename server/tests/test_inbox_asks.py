"""The `asks` section of the Inbox (Phase 4, plan A1a cases 6 to 13): who is listed, where the
deadline falls, in which order, how the list is cut, what an item carries."""

from datetime import UTC, datetime, timedelta

from inbox_support import (
    approval_of,
    ask_loic,
    forge_approval,
    freeze,
    inbox,
    number,
    publish,
    secret,
    set_expiry,
    set_received,
    shifted,
)
from sqlalchemy import delete, select, update

from nexus.clock import TZ, now
from nexus.events import service as events
from nexus.events.rules import Envelope
from nexus.models import Approval

ITEM_KEYS = {"event", "agent", "kind", "subject", "task", "at", "received_at", "body", "options",
             "consequence", "approval"}


def subjects(listed: list[dict]) -> list[str]:
    return [a["subject"] for a in listed]


def test_the_deadline_itself_is_expired_and_one_microsecond_later_is_pending(client, monkeypatch):
    deadline = datetime(2026, 12, 20, 10, tzinfo=TZ)
    due = ask_loic(client, subject="À l'échéance")
    later = ask_loic(client, subject="Une microseconde après")
    set_expiry(client, approval_of(due), deadline)
    set_expiry(client, approval_of(later), deadline + timedelta(microseconds=1))
    freeze(monkeypatch, deadline.astimezone(UTC))  # the same instant, in another zone

    asks = inbox(client)["asks"]

    assert [(a["subject"], a["approval"]["status"]) for a in asks["items"]] == [
        ("Une microseconde après", "pending")]
    assert [(a["subject"], a["approval"]["status"]) for a in asks["expired"]] == [
        ("À l'échéance", "expired")]


def test_an_ask_expired_exactly_seven_days_ago_is_listed_one_second_more_is_not(
    client, monkeypatch
):
    measured = datetime(2026, 10, 28, 12, tzinfo=TZ)  # the window crosses the DST change
    edge = ask_loic(client, subject="Sept jours pile")
    past = ask_loic(client, subject="Sept jours et une seconde")
    set_expiry(client, approval_of(edge), shifted(measured, days=-7))
    set_expiry(client, approval_of(past), shifted(measured, days=-7, seconds=-1))
    freeze(monkeypatch, measured)

    asks = inbox(client)["asks"]

    assert asks["items"] == []
    assert subjects(asks["expired"]) == ["Sept jours pile"]
    assert asks["expired_total"] == 1


def test_only_asks_addressed_to_the_reader_by_someone_else_are_listed(client):
    publish(client, subject="Pour Helios seul", needs=["helios"])  # no approval is opened
    forged = publish(client, subject="Approbation forgée", needs=["helios"])
    forge_approval(client, forged["id"])
    publish(client, actor="loic", subject="De Loïc à Loïc", needs=["loic"])
    own = publish(client, actor="loic", subject="Écrite par Loïc", needs=["loic", "helios"])
    forge_approval(client, own["id"])
    old = ask_loic(client, subject="Avant 0004")
    with client.app.state.sessionmaker() as session:
        session.execute(delete(Approval).where(Approval.id == number(approval_of(old))))
        session.commit()
    ask_loic(client, subject="Pour Loïc et Helios", needs=["loic", "helios"])

    asks = inbox(client)["asks"]

    assert subjects(asks["items"]) == ["Pour Loïc et Helios"]
    assert asks["expired"] == [] and asks["total"] == 1


def test_a_treated_ask_is_neither_waiting_nor_expired(client):
    answered = ask_loic(client, subject="Répondue")
    approved = ask_loic(client, "needs_human", subject="Validée")
    rejected = ask_loic(client, "needs_human", subject="Refusée")
    ask_loic(client, subject="En attente")
    res = client.post(f"/api/approvals/{approval_of(answered)}/answer", json={"text": "oui"})
    assert res.status_code == 200, res.text
    res = client.post(f"/api/approvals/{approval_of(approved)}/decision",
                      json={"decision": "approved", "choice": 0})
    assert res.status_code == 200, res.text
    res = client.post(f"/api/approvals/{approval_of(rejected)}/decision",
                      json={"decision": "rejected"})
    assert res.status_code == 200, res.text

    asks = inbox(client)["asks"]

    assert subjects(asks["items"]) == ["En attente"] and asks["expired"] == []


def test_items_come_soonest_deadline_first_on_instants_not_text(client, monkeypatch):
    measured = freeze(monkeypatch, datetime(2026, 10, 24, 12, tzinfo=TZ))
    deadlines = {
        # The folded hour of 2026-10-25: 02:15+01:00 comes AFTER 02:30+02:00.
        "Repliée tard": datetime.fromisoformat("2026-10-25T02:15:00+01:00"),
        "Repliée tôt": datetime.fromisoformat("2026-10-25T02:30:00+02:00"),
        "Seconde ronde": datetime.fromisoformat("2026-10-26T10:00:01+00:00"),
        "Microsecondes": datetime.fromisoformat("2026-10-26T10:00:00.500000+00:00"),
        "Même échéance, reçue après": datetime.fromisoformat("2026-10-27T10:00:00+00:00"),
        "Même échéance, reçue avant": datetime.fromisoformat("2026-10-27T10:00:00+00:00"),
        "Lointaine, à la seconde": datetime.fromisoformat("2100-01-01T00:00:00+00:00"),
        "Lointaine, microsecondes": datetime.fromisoformat("2099-12-31T23:59:59.999999+00:00"),
    }
    created = {name: ask_loic(client, subject=name) for name in deadlines}
    for name, deadline in deadlines.items():
        set_expiry(client, approval_of(created[name]), deadline)
    set_received(client, created["Même échéance, reçue après"]["id"], shifted(measured, hours=-1))
    set_received(client, created["Même échéance, reçue avant"]["id"], shifted(measured, hours=-2))
    same = shifted(measured, hours=-3)
    for name in ("Sans échéance A", "Sans échéance B"):
        set_received(client, ask_loic(client, subject=name)["id"], same)
    oldest = ask_loic(client, subject="Sans échéance, la plus ancienne")
    set_received(client, oldest["id"], shifted(measured, days=-3))
    expired = {name: ask_loic(client, subject=name) for name in (
        "Expirée hier", "Expirée il y a deux heures", "Expirée hier aussi")}
    for name, delta in (("Expirée hier", {"days": -1}), ("Expirée il y a deux heures",
                                                          {"hours": -2}),
                        ("Expirée hier aussi", {"days": -1})):
        set_expiry(client, approval_of(expired[name]), shifted(measured, **delta))

    asks = inbox(client)["asks"]

    assert subjects(asks["items"]) == [
        "Repliée tôt", "Repliée tard", "Microsecondes", "Seconde ronde",
        "Même échéance, reçue avant", "Même échéance, reçue après",
        "Lointaine, microsecondes", "Lointaine, à la seconde",
        "Sans échéance, la plus ancienne", "Sans échéance A", "Sans échéance B",
    ]
    assert subjects(asks["expired"]) == [
        "Expirée il y a deux heures", "Expirée hier aussi", "Expirée hier"]


def _publish_many(client, count: int) -> None:
    """`count` asks through the service, one committed transaction each (faster than HTTP)."""
    with client.app.state.sessionmaker() as session:
        for n in range(count):
            envelope = Envelope(actor="mnema", kind="question", subject=f"Lot {n}",
                                needs=["loic"])
            events.publish(session, envelope, f"evt_lot_{n}", now())
            session.commit()


def test_both_lists_are_cut_at_the_limit_and_say_so(client, monkeypatch):
    _publish_many(client, 201)
    measured = freeze(monkeypatch, shifted(now(), minutes=1))
    with client.app.state.sessionmaker() as session:
        ids = sorted(session.scalars(select(Approval.id)))

    asks = inbox(client)["asks"]
    assert (len(asks["items"]), asks["total"], asks["truncated"]) == (200, 201, True)
    assert f"nx-appr-{ids[-1]}" not in {a["approval"]["ref"] for a in asks["items"]}

    set_expiry(client, f"nx-appr-{ids[0]}", shifted(measured, days=-20))  # out of both lists
    asks = inbox(client)["asks"]
    assert (len(asks["items"]), asks["total"], asks["truncated"]) == (200, 200, False)
    asks = inbox(client, limit=1)["asks"]
    assert (len(asks["items"]), asks["total"], asks["truncated"]) == (1, 200, True)

    with client.app.state.sessionmaker() as session:
        session.execute(update(Approval).values(expires_at=shifted(measured, days=-1)))
        session.commit()
    asks = inbox(client)["asks"]
    assert asks["items"] == [] and asks["total"] == 0
    assert (len(asks["expired"]), asks["expired_total"], asks["expired_truncated"]) == (
        200, 201, True)
    # Same deadline for all: the highest approval number first, the lowest is the one cut.
    assert f"nx-appr-{ids[0]}" not in {a["approval"]["ref"] for a in asks["expired"]}

    set_expiry(client, f"nx-appr-{ids[0]}", shifted(measured, days=-20))
    asks = inbox(client)["asks"]
    assert (len(asks["expired"]), asks["expired_total"], asks["expired_truncated"]) == (
        200, 200, False)
    asks = inbox(client, limit=1)["asks"]
    assert (len(asks["expired"]), asks["expired_total"], asks["expired_truncated"]) == (
        1, 200, True)


def test_an_item_has_exactly_the_shape_of_an_ask_of_now(client, monkeypatch):
    task = client.post("/api/tasks", json={"title": "Pont", "objective": "Lire"}).json()["id"]
    ask_loic(client, "needs_human", subject="Publier ?", body="Version finale", task=task,
             payload={"options": ["oui", " non "], "consequence": " Mise en ligne ",
                      "expires_at": (now() + timedelta(days=2)).isoformat()})
    frozen = shifted(now(), minutes=1)
    freeze(monkeypatch, frozen)
    monkeypatch.setattr("nexus.now.now", lambda: frozen)

    [item] = inbox(client)["asks"]["items"]
    [ask] = client.get("/api/now").json()["asks"]

    assert set(item) == ITEM_KEYS
    assert item == ask
    assert item["approval"]["status"] == "pending"
    assert item["approval"]["decided_by"] is None and item["approval"]["decided_at"] is None


def test_secrets_were_masked_at_ingestion_and_nothing_else_is_shown(client):
    token = secret()
    ask_loic(client, "needs_human", subject=f"Clé {token}", body=f"Voici {token}",
             payload={"options": [f"oui {token}", "non"], "consequence": f"Publie {token}"})

    res = client.get("/api/inbox")

    assert res.status_code == 200
    assert token not in res.text
    [item] = res.json()["asks"]["items"]
    assert "[REDACTED]" in item["subject"] and "[REDACTED]" in item["body"]
    assert "[REDACTED]" in item["options"][0] and "[REDACTED]" in item["consequence"]
    for hidden in ("payload", "needs", "version", "request_event_id", "redacted"):
        assert hidden not in item and hidden not in item["approval"]
