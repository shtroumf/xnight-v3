from app.catalog_store import Declinaison, FilmCandidate
from app.planning import (PlanSelector, RankedCandidate, is_good_film, rank_candidates)


def cand(title, year, rank=0, sid=None):
    d = Declinaison(str(sid or title), "FR ★ " + title, "FR ✪ ACTION", "mp4",
                    "FHD" if rank == 0 else "HD", 1080 if rank == 0 else 720, rank, "vf")
    return FilmCandidate(title.lower(), title, year, [d])


def tmdb(id_, title, year, avg=7.5, votes=1000, pop=10.0, genres=None, date=None):
    return {"id": id_, "title": title, "original_title": title,
            "release_date": date or (str(year) + "-06-01"), "vote_average": avg,
            "vote_count": votes, "popularity": pop, "genre_ids": genres or [28]}


def test_good_film_thresholds_souple():
    assert is_good_film(tmdb(1, "A", 2024, avg=7.0, votes=200)) is True
    assert is_good_film(tmdb(2, "B", 2024, avg=6.99, votes=5000)) is False
    assert is_good_film(tmdb(3, "C", 2024, avg=8.5, votes=199)) is False


def test_ranking_fhd_first_then_note_then_votes_then_popularity_then_recency():
    cs = [cand("HD star", 2024, rank=1), cand("FHD low", 2020, rank=0),
          cand("FHD high", 2022, rank=0), cand("FHD recent", 2022, rank=0)]
    matches = {
        ("hd star", 2024): tmdb(1, "HD star", 2024, avg=9.0, votes=5000),
        ("fhd low", 2020): tmdb(2, "FHD low", 2020, avg=7.1, votes=1000),
        ("fhd high", 2022): tmdb(3, "FHD high", 2022, avg=8.0, votes=1000),
        ("fhd recent", 2022): tmdb(4, "FHD recent", 2022, avg=8.0, votes=1000, date="2022-11-01"),
    }
    anim, live = rank_candidates(cs, matches)
    assert [r.title for r in live] == ["FHD recent", "FHD high", "FHD low", "HD star"]


def test_balance_target_two_animation_five_live_and_three_spares():
    anim = [RankedCandidate(cand(f"A{i}", 2020 + i), tmdb(100 + i, f"A{i}", 2020 + i, genres=[16])) for i in range(5)]
    live = [RankedCandidate(cand(f"L{i}", 2020 + i), tmdb(200 + i, f"L{i}", 2020 + i)) for i in range(9)]
    sel = PlanSelector(anim, live)
    plan, spares = [], []
    while True:
        nxt = sel.next_candidate()
        if not nxt:
            break
        rc, kind = nxt
        if kind == "plan":
            sel.accepted_plan.append(rc); plan.append(rc)
        else:
            sel.accepted_spares.append(rc); spares.append(rc)
    assert len(plan) == 7 and len(spares) == 3
    assert sum(1 for r in plan if r.is_animation) == 2
    assert sum(1 for r in plan if not r.is_animation) == 5


def test_balance_tolerates_missing_animation_queue():
    live = [RankedCandidate(cand(f"L{i}", 2020 + i), tmdb(200 + i, f"L{i}", 2020 + i)) for i in range(10)]
    sel = PlanSelector([], live)
    plan = []
    while len(plan) < 7:
        nxt = sel.next_candidate()
        assert nxt is not None
        rc, kind = nxt
        assert kind == "plan"
        sel.accepted_plan.append(rc); plan.append(rc)
    assert len(plan) == 7 and all(not r.is_animation for r in plan)
