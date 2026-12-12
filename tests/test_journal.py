def _login(client):
    client.post("/api/auth/login", json={"login": "walseg01", "password": "walseg01"})


def test_journal_seed_rows(client):
    _login(client)
    res = client.get("/api/journal/recent")
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) >= 1
    assert any(row["action"] == "seed_segment" for row in items)


def test_slotbook_discover(client):
    _login(client)
    res = client.get("/api/slotbook/faults")
    items = res.json()["items"]
    assert len(items) == 15
    slugs = {item["slug"] for item in items}
    assert "torn_magic" in slugs
    assert "mix_read_quarantine" in slugs
    # 仅 02 号切口（记录长度越出页界）按甲路径接线，其余仍为空桩。
    wired = {item["slug"] for item in items if item["wired"]}
    assert wired == {"len_past_page"}
    len_cut = next(item for item in items if item["slug"] == "len_past_page")
    assert len_cut["selected_path"] == "whole_page_reject"
