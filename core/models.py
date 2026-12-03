"""CourtCommand data model: Event → Level → Division, plus players, teams, matches and scores."""
from django.conf import settings
from django.db import models


class Event(models.Model):
    TOURNAMENT, LEAGUE = "TOURNAMENT", "LEAGUE"
    FORMAT_CHOICES = [(TOURNAMENT, "One-day tournament"), (LEAGUE, "Multi-week league")]

    name = models.CharField(max_length=120)
    venue = models.CharField(max_length=120, default="Waco Regional Tennis Center")
    court_count = models.PositiveIntegerField(default=8)
    format = models.CharField(max_length=12, choices=FORMAT_CHOICES)
    start_date = models.DateField()
    start_time = models.CharField(max_length=5)  # "HH:MM"
    end_time = models.CharField(max_length=5)
    game_minutes = models.PositiveIntegerField(default=30)
    buffer_minutes = models.PositiveIntegerField(default=0)
    weeks = models.PositiveIntegerField(default=1)
    day_of_week = models.PositiveIntegerField(null=True, blank=True)  # 0=Monday (Python weekday)
    points_to_win = models.PositiveIntegerField(default=11)
    win_by_2 = models.BooleanField(default=True)
    players_can_score = models.BooleanField(default=False)
    published = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    @property
    def is_league(self):
        return self.format == self.LEAGUE


class EventAdmin(models.Model):
    OWNER, CO_ADMIN = "OWNER", "CO_ADMIN"
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="admins")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="event_roles")
    email = models.EmailField()
    role = models.CharField(max_length=10, choices=[(OWNER, "Owner"), (CO_ADMIN, "Co-Admin")])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("event", "email")]
        ordering = ["created_at"]


class Level(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="levels")
    name = models.CharField(max_length=40)
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "id"]


class Division(models.Model):
    MENS, WOMENS, MIXED, SCRAMBLE = "MENS", "WOMENS", "MIXED", "SCRAMBLE"
    TYPE_CHOICES = [(MENS, "Men's"), (WOMENS, "Women's"), (MIXED, "Mixed"), (SCRAMBLE, "Scramble")]

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="divisions")
    level = models.ForeignKey(Level, on_delete=models.CASCADE, related_name="divisions")
    name = models.CharField(max_length=60)
    type = models.CharField(max_length=10, choices=TYPE_CHOICES)
    settings = models.JSONField(default=dict)  # see core.validation.DEFAULT_SETTINGS
    sort_order = models.IntegerField(default=0)

    class Meta:
        ordering = ["level__sort_order", "sort_order", "id"]

    @property
    def full_name(self):
        return f"{self.level.name} {self.name}"


class Player(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="players")
    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name="players")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    name = models.CharField(max_length=80)
    gender = models.CharField(max_length=1, default="X")  # M | F | X
    skill = models.FloatField(default=3.0)
    email = models.EmailField(blank=True, default="")
    phone = models.CharField(max_length=30, blank=True, default="")
    is_sub = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    @property
    def initials(self):
        parts = self.name.split()
        if not parts:
            return "?"
        return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


class Team(models.Model):
    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name="teams")
    name = models.CharField(max_length=60)
    active = models.BooleanField(default=True)  # False = withdrawn
    members = models.ManyToManyField(Player, through="TeamMember", related_name="teams")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class TeamMember(models.Model):
    team = models.ForeignKey(Team, on_delete=models.CASCADE)
    player = models.ForeignKey(Player, on_delete=models.CASCADE)

    class Meta:
        unique_together = [("team", "player")]


class Court(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="courts")
    number = models.PositiveIntegerField()
    name = models.CharField(max_length=40)

    class Meta:
        unique_together = [("event", "number")]
        ordering = ["number"]


class Session(models.Model):
    """A league night (week) or the single tournament day."""

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="sessions")
    number = models.PositiveIntegerField()
    date = models.DateField()

    class Meta:
        unique_together = [("event", "number")]
        ordering = ["number"]


class Match(models.Model):
    SCHEDULED, IN_PROGRESS, FINAL = "SCHEDULED", "IN_PROGRESS", "FINAL"
    STATUS_CHOICES = [(SCHEDULED, "Upcoming"), (IN_PROGRESS, "Live"), (FINAL, "Final")]

    division = models.ForeignKey(Division, on_delete=models.CASCADE, related_name="matches")
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="matches")
    court = models.ForeignKey(Court, null=True, blank=True, on_delete=models.SET_NULL, related_name="matches")
    start_minutes = models.PositiveIntegerField()  # minutes after midnight, venue local time
    round = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=SCHEDULED)
    team_a = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="matches_a")
    team_b = models.ForeignKey(Team, null=True, blank=True, on_delete=models.SET_NULL, related_name="matches_b")
    # Round-robin ("POOL") games count toward standings; "PLAYOFF" games make up the bracket.
    POOL, PLAYOFF = "POOL", "PLAYOFF"
    stage = models.CharField(max_length=8, default=POOL)
    playoff_round = models.PositiveIntegerField(null=True, blank=True)  # 1 = first playoff round
    playoff_slot = models.PositiveIntegerField(null=True, blank=True)  # position within that round (0-based)
    seed_a = models.PositiveIntegerField(null=True, blank=True)
    seed_b = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["session__number", "start_minutes", "court__number"]


class MatchPlayer(models.Model):
    """Who actually played on each side (snapshot per match, so subs and scramble rotations never rewrite history)."""

    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="slots")
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="match_slots")
    side = models.CharField(max_length=1)  # A | B

    class Meta:
        unique_together = [("match", "player")]


class Score(models.Model):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="scores")
    game_number = models.PositiveIntegerField(default=1)
    score_a = models.PositiveIntegerField()
    score_b = models.PositiveIntegerField()
    entered_by = models.CharField(max_length=120, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("match", "game_number")]


class Absence(models.Model):
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="absences")
    team = models.ForeignKey(Team, null=True, blank=True, on_delete=models.CASCADE)
    player = models.ForeignKey(Player, null=True, blank=True, on_delete=models.CASCADE)


class AccessCode(models.Model):
    DIVISION, SPECTATOR = "DIVISION", "SPECTATOR"
    code = models.CharField(max_length=20, unique=True)
    type = models.CharField(max_length=10, choices=[(DIVISION, "Division"), (SPECTATOR, "Spectator")])
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="access_codes")
    division = models.OneToOneField(Division, null=True, blank=True, on_delete=models.CASCADE, related_name="code")
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)


class CheckIn(models.Model):
    """A player tapping "I'm here" (or an admin marking them) for one league night / tournament day."""

    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name="checkins")
    player = models.ForeignKey(Player, on_delete=models.CASCADE, related_name="checkins")
    by_admin = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("session", "player")]
