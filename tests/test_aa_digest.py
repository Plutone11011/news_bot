from news_bot.sources.artificial_analysis.boards import (
    BOARDS,
    Board,
    field,
    fmt_score,
    param_billions,
    size_filter,
)
from news_bot.sources.artificial_analysis.digest import build_digest, movement, rank, snapshot

BOARD = Board("b", "B", "g", "ds", field("score"), fmt_score)
LOW = Board("l", "L", "g", "ds", field("score"), fmt_score, higher_is_better=False)


def _it(i: str, score):
    return {"id": i, "name": f"M{i}", "model_creator": {"name": "C"}, "score": score}


def test_rank_desc_drops_nulls_and_is_stable():
    items = [_it("a", 1), _it("b", None), _it("c", 3), _it("d", 3)]
    r = rank(items, BOARD)
    assert [e.id for e in r] == ["c", "d", "a"]
    assert [e.rank for e in r] == [1, 2, 3]
    assert r[0].creator == "C"


def test_rank_ascending():
    r = rank([_it("a", 0.2), _it("b", 0.05)], LOW)
    assert [e.id for e in r] == ["b", "a"]


def test_movement_arrows():
    prev = {"a": 1, "b": 2, "c": 3}
    assert movement(1, "b", prev, {"a", "b", "c", "x"}) == "▲1"
    assert movement(3, "a", prev, None) == "▼2"
    assert movement(3, "c", prev, None) == ""
    assert movement(2, "x", prev, {"a", "b", "c", "x"}) == "↑"
    assert movement(2, "new", prev, {"a", "b", "c"}) == "🆕"
    assert movement(1, "a", None, None) == ""


def test_digest_first_run_has_no_baseline():
    d = build_digest({"ds": [_it("a", 1)]}, [BOARD], None, date="2026-11-26", tier="free")
    assert not d.has_baseline
    assert d.new_models == {}
    assert d.boards[0].entries[0].movement == ""


def test_digest_diff_against_snapshot():
    ds1 = {"ds": [_it("a", 3), _it("b", 2)]}
    d1 = build_digest(ds1, [BOARD], None, date="2026-11-25", tier="free")
    snap = snapshot(d1, ds1, None)

    ds2 = {"ds": [_it("a", 3), _it("b", 2), _it("n", 9)]}
    d2 = build_digest(ds2, [BOARD], snap, date="2026-11-26", tier="free")
    entries = d2.boards[0].entries
    assert [(e.id, e.movement) for e in entries] == [("n", "🆕"), ("a", "▼1"), ("b", "▼1")]
    assert [it["id"] for it in d2.new_models["ds"]] == ["n"]
    assert d2.boards[0].leader_changed
    assert d2.boards[0].prev_leader == ("a", "Ma")


def test_snapshot_keeps_known_ids_when_dataset_fails():
    ds1 = {"ds": [_it("a", 1)]}
    snap1 = snapshot(build_digest(ds1, [BOARD], None, date="d", tier="free"), ds1, None)
    ds2 = {"ds": None}
    snap2 = snapshot(build_digest(ds2, [BOARD], snap1, date="d2", tier="free"), ds2, snap1)
    assert snap2["known_ids"]["ds"] == ["a"]
    assert snap2["boards"]["b"] == [["a", "Ma"]]


def test_open_weights_size_buckets():
    def m(params, open_=True):
        return {"licensing": {"is_open_weights": open_}, "parameters": {"total": params}}

    small = size_filter(4, 40)
    assert small(m(8))
    assert small(m(8_000_000_000))  # raw counts are normalised to billions
    assert not small(m(8, open_=False))
    assert not small(m(70))
    assert param_billions({"parameters": {}}) is None


def test_board_ids_unique():
    ids = [b.id for b in BOARDS]
    assert len(ids) == len(set(ids))
