"""Standings per division and fun stats (streaks, player of the week, …)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .ranking import RankGame, StandingRow, Streak, current_streak, rank_standings
from .viewmodel import DivisionView, EventView, MatchView


@dataclass
class StandingView:
    row: StandingRow
    name: str
    sub: str

    def __getattr__(self, item):  # lets templates use s.wins, s.rank_label, …
        return getattr(self.row, item)


def final_games(matches: list[MatchView]) -> list[MatchView]:
    return [m for m in matches if m.is_final]


def division_standings(div: DivisionView, matches: list[MatchView], week: Optional[int] = None) -> list[StandingView]:
    games = final_games([m for m in matches if m.division_id == div.id and m.stage == "POOL" and (week is None or m.week == week)])
    played = {e for g in games for e in (*g.entities_a, *g.entities_b)}
    if div.team_mode:
        entity_ids = [t.id for t in div.teams if t.active or t.id in played]
    else:
        entity_ids = [p.id for p in div.players if p.active or p.id in played]
    rows = rank_standings(entity_ids, [RankGame(tuple(g.entities_a), tuple(g.entities_b), g.score_a or 0, g.score_b or 0) for g in games])
    teams = {t.id: t for t in div.teams}
    players = {p.id: p for p in div.players}
    out = []
    for r in rows:
        if div.team_mode:
            t = teams.get(r.id)
            out.append(StandingView(r, t.name if t else "?", " & ".join(t.member_names) if t else ""))
        else:
            p = players.get(r.id)
            out.append(StandingView(r, p.name if p else "?", "Sub" if p and p.is_sub else ""))
    return out


def current_week(ev: EventView) -> int:
    weeks = [m.week for m in ev.matches if m.is_final or m.status == "IN_PROGRESS"]
    return max([1, *weeks])


def short_reason(reason: Optional[str]) -> str:
    if not reason:
        return ""
    last = reason.split("→")[-1].strip()
    if last.startswith("Won head-to-head"):
        return "Won H2H"
    if last.startswith("Lost head-to-head"):
        return "Lost H2H"
    if last.startswith("Head-to-head vs"):
        return "H2H " + last.split(":")[-1].strip()
    if "more total points" in last or last.startswith("more"):
        return "More pts"
    if "fewer total points" in last or last.startswith("fewer"):
        return "Fewer pts"
    if "next-most" in last:
        return "Mid pts"
    if "shared" in last:
        return "Shared"
    return "Tiebreak"


@dataclass
class PlayerGame:
    match: MatchView
    won: bool
    pf: int
    pa: int
    partner_ids: list[str]


def games_for_player(player_id: str, matches: list[MatchView]) -> list[PlayerGame]:
    out = []
    for m in sorted(final_games(matches), key=lambda m: (m.week, m.start_minutes)):
        on_a = player_id in m.players_a
        if not on_a and player_id not in m.players_b:
            continue
        pf = (m.score_a if on_a else m.score_b) or 0
        pa = (m.score_b if on_a else m.score_a) or 0
        out.append(PlayerGame(m, pf > pa, pf, pa, [p for p in (m.players_a if on_a else m.players_b) if p != player_id]))
    return out


@dataclass
class PlayerCard:
    wins: int
    losses: int
    played: int
    win_pct: float
    points_for: int
    points_against: int
    streak: Streak
    best_win: Optional[str]
    shutouts: int
    comebacks: int
    distinct_partners: int

    @property
    def diff(self) -> int:
        return self.points_for - self.points_against


def player_card(player_id: str, matches: list[MatchView]) -> PlayerCard:
    games = games_for_player(player_id, matches)
    wins = sum(g.won for g in games)
    best = None
    best_margin = -1
    comebacks = 0
    for i, g in enumerate(games):
        if g.won and g.pf - g.pa > best_margin:
            best_margin = g.pf - g.pa
            vs = g.match.label_b if player_id in g.match.players_a else g.match.label_a
            best = f"{g.pf}-{g.pa} vs {vs}"
        if g.won and i > 0 and not games[i - 1].won:
            comebacks += 1
    return PlayerCard(
        wins, len(games) - wins, len(games), wins / len(games) if games else 0.0,
        sum(g.pf for g in games), sum(g.pa for g in games), current_streak(["W" if g.won else "L" for g in games]),
        best, sum(1 for g in games if g.won and g.pa == 0), comebacks, len({p for g in games for p in g.partner_ids}),
    )


@dataclass
class FunStats:
    biggest_win: Optional[dict]
    shutouts: list[dict]
    player_of_week: Optional[dict]
    most_improved: Optional[dict]
    hot: list[dict]
    cold: list[dict]


def fun_stats(ev: EventView, division_id: Optional[str] = None, week: Optional[int] = None) -> FunStats:
    matches = [m for m in ev.matches if not division_id or m.division_id == division_id]
    finals = final_games(matches)
    div_name = {d.id: d.full_name for d in ev.divisions}
    biggest = None
    shutouts = []
    for m in finals:
        a, b = m.score_a or 0, m.score_b or 0
        label = f"{m.label_a} over {m.label_b}" if a > b else f"{m.label_b} over {m.label_a}"
        score = f"{max(a, b)}-{min(a, b)}"
        if not biggest or abs(a - b) > biggest["margin"]:
            biggest = {"label": label, "score": score, "margin": abs(a - b), "division": div_name.get(m.division_id, "")}
        if min(a, b) == 0:
            shutouts.append({"label": label, "score": score, "division": div_name.get(m.division_id, "")})

    wk = week or max([0, *[m.week for m in finals]])
    pow_ = improved = None
    hot, cold = [], []
    for d in ev.divisions:
        if division_id and d.id != division_id:
            continue
        for p in d.players:
            games = games_for_player(p.id, finals)
            if not games:
                continue
            s = current_streak(["W" if g.won else "L" for g in games])
            if s.kind == "W" and s.count >= 3:
                hot.append({"name": p.name, "count": s.count, "division": d.full_name})
            if s.kind == "L" and s.count >= 3:
                cold.append({"name": p.name, "count": s.count, "division": d.full_name})
            if ev.event.is_league and wk:
                this_week = [g for g in games if g.match.week == wk]
                diff = sum(g.pf - g.pa for g in this_week)
                if this_week and (not pow_ or diff > pow_["diff"]):
                    pow_ = {"week": wk, "name": p.name, "diff": diff, "division": d.full_name}
                prev = [g for g in games if g.match.week == wk - 1]
                if this_week and prev:
                    gain = sum(g.won for g in this_week) / len(this_week) - sum(g.won for g in prev) / len(prev)
                    if gain > 0 and (not improved or gain > improved["gain"]):
                        improved = {"name": p.name, "gain": gain, "gain_pct": round(gain * 100), "division": d.full_name}
    hot.sort(key=lambda h: -h["count"])
    cold.sort(key=lambda h: -h["count"])
    return FunStats(biggest, shutouts, pow_, improved, hot, cold)
