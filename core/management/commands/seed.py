"""python manage.py seed — builds the "Waco Regional Fall Pickleball League" demo. Safe to re-run (wipes data first)."""
import math
import random
from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import AccessCode, Division, Event, EventAdmin, Match, Score
from core.ranking import RankGame, rank_standings
from core.scheduler import format_minutes
from core.services import create_event
from core.validation import PlayerInput, clean_settings

MEN = "James Marcus Diego Tyler Ben Andre Luis Kevin Ryan Caleb Noah Eli Jordan Sam Wes Hector Grant Owen Miles Trent Isaac Cole Dante Reid Paul Zach Ivan Jared Mason Drew Victor Lane Jesse Brady Omar Tate Felix Rhett Silas Abe".split()
WOMEN = "Maria Hannah Priya Leah Grace Tasha Elena Kayla Nora Jade Ruth Bella Mia Sofia Claire Dana Ivy Lucy Rosa Tara Wren Faith Gina Holly Joy Kim Lena Megan Nina Paige".split()
LAST = "Garcia Nguyen Patel Johnson Brooks Reyes Kim Foster Hughes Ramirez Bennett Carter Diaz Ellis Flores Gray Hayes Jenkins Long Morgan Ortiz Price Ross Sanders Torres Wells Young Bishop Cruz Dunn Fisher Holt Lowe Mendez Nash Perry Quinn Shaw Vance Wade".split()


class Command(BaseCommand):
    help = "Seed the demo league (wipes existing data)."

    def handle(self, *args, **opts):
        rng = random.Random(20261103)
        counters = {"m": 0, "w": 0, "l": 0}

        def name(kind):
            first = (MEN if kind == "m" else WOMEN)[counters[kind] % (len(MEN) if kind == "m" else len(WOMEN))]
            counters[kind] += 1
            last = LAST[counters["l"] % len(LAST)]
            counters["l"] += 1
            return f"{first} {last}"

        def roster(kind, count, base):
            skill = lambda: round(base - 0.4 + rng.random() * 0.8, 1)  # noqa: E731
            out = []
            if kind == "MENS":
                out = [PlayerInput(name("m"), "M", "", skill()) for _ in range(count * 2)]
            elif kind == "MIXED":
                for _ in range(count):
                    out += [PlayerInput(name("m"), "M", "", skill()), PlayerInput(name("w"), "F", "", skill())]
            else:
                out = [PlayerInput(name("w"), "F", "", skill()) if i % 2 else PlayerInput(name("m"), "M", "", skill()) for i in range(count)]
            return out

        def st(**over):
            return clean_settings({"schedule_mode": "TOTAL_GAMES", "games_per_team": 12, **over})

        def div(name_, type_, players, **s):
            return {"name": name_, "type": type_, "players": players, "pairing": "NONE" if type_ == "SCRAMBLE" else "BALANCED", "settings": st(**s)}

        self.stdout.write("Resetting database…")
        Event.objects.all().delete()
        User = get_user_model()
        User.objects.filter(email__in=["admin@demo.com", "coadmin@demo.com"]).delete()
        admin = User.objects.create_user(username="admin@demo.com", email="admin@demo.com", password="password123", first_name="Alex", last_name="Rivera")
        coadmin = User.objects.create_user(username="coadmin@demo.com", email="coadmin@demo.com", password="password123", first_name="Casey", last_name="Morgan")

        data = {
            "name": "Waco Regional Fall Pickleball League", "venue": "Waco Regional Tennis Center", "court_count": 8, "format": "LEAGUE",
            "start_date": date(2026, 11, 3), "start_time": "18:00", "end_time": "21:00", "game_minutes": 30, "buffer_minutes": 0, "weeks": 6,
            "points_to_win": 11, "win_by_2": True, "players_can_score": True, "publish": True,
            "levels": [
                {"name": "Beginner", "divisions": [
                    div("Mixed", "MIXED", roster("MIXED", 6, 2.6), court_numbers=[1, 2, 3], start_time="18:00", end_time="19:00", color="blue"),
                    div("Men's", "MENS", roster("MENS", 6, 2.7), court_numbers=[4, 5, 6], start_time="18:00", end_time="19:00", color="teal"),
                    div("Scramble", "SCRAMBLE", roster("SCRAMBLE", 9, 2.8), games_per_team=10, court_numbers=[7, 8], start_time="18:00", end_time="19:00", color="pink"),
                ]},
                {"name": "Intermediate", "divisions": [
                    div("Mixed", "MIXED", roster("MIXED", 8, 3.5), court_numbers=[1, 2, 3, 4], start_time="19:00", end_time="20:00", color="indigo"),
                    div("Men's", "MENS", roster("MENS", 6, 3.5), court_numbers=[5, 6, 7], start_time="19:00", end_time="20:00", color="orange"),
                ]},
                {"name": "Advanced", "divisions": [
                    div("Mixed", "MIXED", roster("MIXED", 6, 4.4), court_numbers=[1, 2, 3], start_time="20:00", end_time="21:00", color="purple"),
                    div("Men's", "MENS", roster("MENS", 8, 4.5), court_numbers=[4, 5, 6, 7], start_time="20:00", end_time="21:00", color="green"),
                ]},
            ],
        }
        self.stdout.write("Creating league and generating schedules…")
        event = create_event(data, admin)
        EventAdmin.objects.create(event=event, user=coadmin, email=coadmin.email, role=EventAdmin.CO_ADMIN)

        def score_for(a_wins):
            lo, hi = (10, 12) if rng.random() < 0.12 else (rng.randint(1, 9), 11)
            return (hi, lo) if a_wins else (lo, hi)

        with transaction.atomic():
            for d in Division.objects.filter(event=event).select_related("level").prefetch_related("teams__teammember_set__player", "players"):
                matches = list(d.matches.select_related("session").prefetch_related("slots").order_by("session__number", "start_minutes"))
                played = [m for m in matches if m.session.number <= 2]
                is_team = d.type != "SCRAMBLE"

                def ent(m, side):
                    if is_team:
                        return (str(m.team_a_id if side == "A" else m.team_b_id),)
                    return tuple(str(s.player_id) for s in m.slots.all() if s.side == side)

                skill = {str(t.id): sum(tm.player.skill for tm in t.teammember_set.all()) for t in d.teams.all()}
                skill.update({str(p.id): p.skill for p in d.players.all()})
                strength = lambda ids: sum(skill.get(i, 0) for i in ids)  # noqa: E731

                results = []
                if d.level.name == "Intermediate" and d.type == "MIXED":
                    ids = [str(t.id) for t in d.teams.all()]
                    for attempt in range(50000):
                        trial = [score_for(rng.random() < 0.5) for _ in played]
                        rows = rank_standings(ids, [RankGame(ent(m, "A"), ent(m, "B"), *trial[i]) for i, m in enumerate(played)])
                        if sum(1 for r in rows if r.tiebreak and "Head-to-head even" in r.tiebreak) >= 3 and any(r.hot for r in rows):
                            results = trial
                            self.stdout.write(f"  3-way circular tie found for Intermediate Mixed after {attempt + 1} tries")
                            break
                if not results:
                    for m in played:
                        diff = strength(ent(m, "A")) - strength(ent(m, "B"))
                        if d.level.name == "Advanced" and d.type == "MENS":
                            p_a = 1.0 if diff >= 0 else 0.0  # deterministic so the top team carries a hot streak
                        else:
                            p_a = 1 / (1 + math.exp(-diff * 2.2))
                        results.append(score_for(rng.random() < p_a))
                if d.level.name == "Advanced" and d.type == "MENS" and results:
                    results[0] = (11, 0) if results[0][0] > results[0][1] else (0, 11)  # guarantee a shutout
                Score.objects.bulk_create([Score(match=m, game_number=1, score_a=a, score_b=b, entered_by="seed") for m, (a, b) in zip(played, results)])
                Match.objects.filter(id__in=[m.id for m in played]).update(status=Match.FINAL)
                if d.level.name == "Beginner":  # tonight (week 3): first round is live
                    week3 = [m for m in matches if m.session.number == 3]
                    first = min(m.start_minutes for m in week3)
                    Match.objects.filter(id__in=[m.id for m in week3 if m.start_minutes == first]).update(status=Match.IN_PROGRESS)

        codes = AccessCode.objects.filter(event=event).select_related("division__level").order_by("created_at", "id")
        self.stdout.write(self.style.SUCCESS(f"\n✅ Seeded: {event.name}"))
        self.stdout.write(f"   {Match.objects.filter(division__event=event).count()} matches across 7 divisions, 6 Tuesdays from Nov 3, {format_minutes(18 * 60)}–{format_minutes(21 * 60)}")
        self.stdout.write("\n   Logins (password: password123)\n     Admin:    admin@demo.com\n     Co-Admin: coadmin@demo.com")
        self.stdout.write("\n   Division join codes  →  http://127.0.0.1:8000/play/<code>/")
        for c in codes:
            if c.type == AccessCode.DIVISION:
                self.stdout.write(f"     {(c.division.level.name + ' ' + c.division.name):<24} {c.code}")
        spec = next(c for c in codes if c.type == AccessCode.SPECTATOR)
        self.stdout.write(f"\n   Spectator code       →  http://127.0.0.1:8000/watch/{spec.code}/\n     {'Whole event':<24} {spec.code}\n")
