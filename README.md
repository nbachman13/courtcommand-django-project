# CourtCommand (Django)

A pickleball tournament and league manager for **Waco Regional Tennis Center** (8 courts). It's built to beat Swish on design and flexibility: a guided setup, schedules you can override, 2-tap scoring, and standings that explain their own tiebreakers.

This is the **Django** version. Everything (pages, scheduling engine, rankings) is Python and Django templates.

## Quick start

You need Python 3.11 or newer.

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed              # builds the demo league and prints every code
python manage.py runserver         # http://127.0.0.1:8000
```

For local development, create a `.env` file next to `manage.py` (it is git-ignored):

```
SECRET_KEY=<any long random string>
DEBUG=True
```

Generate a key with `python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"`. Without `.env` the app still runs, using an insecure dev-only key with `DEBUG` off.

Run the tests with `python manage.py test core` (59 tests).

The pages load Tailwind, HTMX and Alpine.js from public CDNs, so the browser needs internet access the first time. For a real deployment, set the `SECRET_KEY` environment variable, leave `DEBUG` unset, and fill in `ALLOWED_HOSTS` in `courtcommand/settings.py`.

### Demo logins (password `password123`)

| Role | Email |
|---|---|
| Admin (event creator) | `admin@demo.com` |
| Co-Admin | `coadmin@demo.com` |

`python manage.py seed` prints every code, for example:

```
Intermediate Mixed       INT-MX-2ZT6   → /play/INT-MX-2ZT6/
Spectator code           WATCH-BLW9    → /watch/WATCH-BLW9/
```

Codes are random and change each time you re-seed. You can also find them in the admin **Access Codes** tab.

### What's in the demo

*Waco Regional Fall Pickleball League*: 8 courts, 6 Tuesdays from Nov 3 2026, 6–9pm, 30-minute games.

| Level | Time block | Divisions |
|---|---|---|
| Beginner | 6–7pm | Mixed (6 teams, courts 1–3), Men's (6 teams, 4–6), Scramble (9 players, 7–8) |
| Intermediate | 7–8pm | Mixed (8 teams, 1–4), Men's (6 teams, 5–7) |
| Advanced | 8–9pm | Mixed (6 teams, 1–3), Men's (8 teams, 4–7) |

Weeks 1–2 are scored, and in week 3 the Beginner first round is **live**. Intermediate Mixed has a **3-way circular head-to-head tie** (A beat B, B beat C, C beat A), which is settled by total points. Several players have 🔥 hot streaks, and there's an 11-0 shutout.

## A phone-first web app (install mode switched off)

> **Right now CourtCommand runs as a normal website.** The "installable app" features below are built but switched off with `PWA_ENABLED = False` in `courtcommand/settings.py`. Set it to `True` to turn them back on.

CourtCommand is built for phones first. It's a **Progressive Web App (PWA)**: people can add it to their home screen and it opens full-screen like a native app, with no App Store needed.

- **Installing:** on iPhone, open the site in Safari, tap Share, then *Add to Home Screen*. On Android, Chrome offers an **Install** button, and players and spectators also see a one-time hint. The installed app opens to `/start/`, which goes straight to your division if you've joined one, or to your events if you're an admin.
- **Phone navigation:** a bottom tab bar for players (Games / Standings / Me), spectators (Live / Schedule / Standings / Streaks) and admins (Schedule / Scores / Standings / Players / More). On tablets and laptops the bar disappears and the top tabs come back.
- **Phone layouts:** the court board turns into a simple list ordered by time, the standings table drops the Pts/Opp columns, and form fields use 16px text so iPhone doesn't zoom in when you tap one. Content is padded so it stays clear of the notch and the home bar.
- **Weak signal at the courts:** the service worker (`core/templates/core/sw.js`) keeps the last copy of each player or spectator page you opened, so your schedule still opens offline. Admin pages are never stored on the device.
- **HTTPS for real phones:** installing (and the service worker) only works over HTTPS, or on `localhost` while developing. To try it on your own phone you'll need the app hosted somewhere with HTTPS.

## Deploying to Render

1. Push this folder to GitHub.
2. On render.com, choose **New → Web Service**, then pick the repository. Set **Runtime** to Python 3 and **Instance type** to Free.
3. **Build Command:**
   `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate && python manage.py seed`
4. **Start Command:** `gunicorn courtcommand.wsgi`
5. **Environment variables:** set `SECRET_KEY` to any long random string (Render's **Generate** button works).

The seed step prints the demo join codes in the build log. The free plan's SQLite database resets on every deploy or restart, so the demo league is recreated each time. The free plan also sleeps after about 15 minutes idle, so the first visit takes up to a minute.

## Who can do what

| Role | How they get in | Can do |
|---|---|---|
| **Admin** | Email + password (bcrypt-hashed, Django sessions) | Create events; manage divisions, players, schedules, scores, codes and co-admins |
| **Co-Admin** | Invited by email on the Co-Admins tab | Exactly the same as Admin on that event (only the creator can delete the event) |
| **Player** | Division join code → pick their name or register | See their next game, schedule, standings and stats; enter their own scores if the event allows it |
| **Spectator** | Spectator code or link, no account | Read-only live board, schedule, standings and streaks |

Permissions are checked on the server for every action (`core/permissions.py`: `event_admin_required`, `can_score`), not just hidden in the UI. Every form is CSRF-protected.

## Pages

| URL | What it is |
|---|---|
| `/` | Join with code · Spectate with code · Admin login |
| `/admin/` | Your events |
| `/admin/new/` | Wizard: Format → Courts & Time → Levels → Divisions → Players → Preview → Publish, with a live preview from the real scheduler |
| `/admin/events/<id>/?tab=…` | Divisions, Players, Schedule (court grid: drag to move or swap), Scores, Standings, Co-Admins, Access Codes |
| `/play/<division code>/` | Player home: **next game (court and time) at the top**, my schedule, standings, my stats |
| `/watch/<event code>/` | Spectator view: Now Playing by court, up next, schedule grid, standings, hot streaks |
| `/card/<player id>/` | Shareable personal stat card |
| `/django-admin/` | Django's built-in data admin (superusers only; create one with `python manage.py createsuperuser`) |

The player and spectator pages refresh their live area every 10 seconds using HTMX.

## Scheduling engine (`core/scheduler.py`)

The engine is pure Python with no Django imports, and is tested in `core/tests/test_scheduler.py`. The wizard's live preview and each division's "what if" summary run the same engine as the real schedule.

1. **How many games?**
   - *Games vs. each team*: `C(n,2) × N`.
   - *Total games per team*: `⌊n × X / 2⌋`.
   - *Scramble*: `⌈n × X / 4⌉` (X games per player).
   - **Max games** overrides the result in either direction. Going over is never blocked. You get a warning like *"This adds 4 games and pushes the finish to 9:20pm."*, and the extra games go to whoever has played least.
2. **Spread across weeks.** In a league, games are split evenly over the weeks being generated. If absences leave a week short, the remaining games carry over to the next week.
3. **Who plays whom.**
   - A clean round robin uses the **circle method**. Each pair meets exactly once per cycle, and with an odd number of teams everyone gets exactly one bye.
   - Everything else uses a **fairness-weighted** pick. The teams who have played least (and sat out most) play first. They're then paired with an exact **minimum-cost matching**: a bitmask search up to 16 participants, and a greedy search with restarts above that. The cost is the number of repeat opponents, squared.
   - **Scramble** picks the players with the fewest games, then matches partners to minimise repeat partnerships, then matches pairs to minimise repeat opponents. With 8 players over 7 rounds, everyone gets at least 6 different partners.
4. **Slots and courts.** Games are packed into time slots on the division's courts, and nobody is ever booked twice in the same slot. A first pass avoids back-to-back games; a second pass fills the courts that are still empty. The starting court rotates each slot so courts get used evenly.
5. **Summary.** You see total games, games per team, rounds, byes, finish time and whether it fits. If it doesn't fit, you get suggestions: more courts, shorter games, or a max-games value that fits.

**Mid-league changes.** Completed and in-progress games are **never changed**. They're fed back in as history so fairness accounts for them. "Regenerate future" only rebuilds unplayed games, starting the week after the last played week (or after the last played time slot in a tournament). It handles withdrawals, weekly absences, subs and late sign-ups.

**Manual edits.** On the Schedule tab you can drag a card to an empty cell to move it, or onto another card to swap them. Tap a card to change its teams, court, time, week or status. Moves and swaps show an **Undo** button in the toast, and double-booked courts or players are outlined in red.

## Ranking rules (`core/ranking.py` → `rank_standings()`)

1. **Win/loss record.** Most wins ranks first. If anyone has played a different number of games, everyone is ranked by **win %** instead. Both W-L and Win % are always shown.
2. **Head-to-head among only the tied players.** For two tied, whoever won their meeting ranks higher. For three or more, it's the combined record against the other tied players. This only applies when every tied player has played every other one. If it's still even (A>B>C>A), or they haven't all met, go to step 3.
3. **Total points scored.**
4. **Still tied → shared rank** ("T-3").

If a step splits a group but leaves a smaller tie, that smaller group starts again at step 2. Point differential is shown for information but never used to rank. Scramble divisions rank individual players, and each player gets their team's result and points. Leagues show **This Week** and **Season** standings.

An ⓘ tag next to each tied name explains its position, for example *"Head-to-head even → more total points (43)"*. Every standings view also has a "How rankings work" panel.

## Playoffs (brackets)

On the admin **Standings** tab, pick a division and choose **Create playoffs**: Top 2–16 teams, which day, and when the first game starts.

- **Seeding comes from the regular-season standings**, using the normal order (1 v 8, 4 v 5, 2 v 7, 3 v 6), so seeds 1 and 2 can only meet in the final. If the number of teams isn't 4, 8 or 16, the top seeds get byes.
- **Every round is scheduled** on the division's courts. Enter scores on the Scores tab as usual, and the winner moves into their next game automatically.
- **Results lock once the next game starts.** After the next round has begun, a playoff result that would change who advanced can't be edited. Clear the later game first.
- **The regular season stays separate.** Playoff games never count toward regular-season standings, and regenerating the schedule never touches them.
- **Who can see it:** the bracket shows under Standings for admins, players and spectators, and crowns a champion when the final is scored. Scramble divisions have no fixed teams, so they can't have a bracket.

The bracket logic lives in `core/bracket.py` (pure, tested) and `core/playoffs.py`.

## Game-day check-in

- **Players** tap **I'm here — check in** on their next-game card. It also shows whether their partner has checked in.
- **Admins** see a **Check-in** panel on the Scores tab (for example, "12 of 16 players here"), grouped by division. Tap any name to check someone in or out. Each game card also shows how many of its players have arrived.

## Fun stats

- 🔥 3+ win streaks and 🧊 3+ loss streaks
- Biggest win margin
- Shutouts (11-0)
- Bounce-back wins
- Player of the Week (best point differential that week)
- Most Improved (biggest gain in win % compared with the week before)
- A shareable stat card for each player

## Swish pain point → our fix

| Swish pain point | CourtCommand fix |
|---|---|
| Cluttered, dated, hard to find things | One main action per screen, plenty of white space, consistent components, light and dark mode |
| Painful on a phone courtside | Mobile-first with 44px+ tap targets; "Court 3 at 6:30" is the first thing a player sees; scores take 2 taps |
| Enter the team count and it just tells you the number of games | Two modes (games vs. each team / total games per team) with a live preview of games, rounds and finish time |
| Can't edit max games or go past the limit | Max games is always editable, even after the schedule is generated; going over shows a plain-language warning, never a block |
| Same criteria for every level and division | Each division has its own mode, counts, max games, courts, time block, singles/doubles and color |
| Breaks when players change week to week | Absences, subs, withdrawals and late sign-ups are handled; "Regenerate future" never touches completed results |
| Opaque standings | The tiebreak reason sits next to every tied name, plus a "How rankings work" panel for everyone |
| Setup takes forever | A 7-step wizard with smart defaults and automatic court splitting; you can launch in under 5 minutes |
| Nothing to keep players engaged | Streak badges, Player of the Week, Most Improved, shareable stat cards, subtle animations |

## Project layout

```
courtcommand/          Django project (settings, root urls)
core/models.py         Event → Level → Division, Player, Team, Match, Score, AccessCode…
core/scheduler.py      pure scheduling engine
core/ranking.py        pure standings and tiebreakers
core/services.py       database ↔ engine (create event, regenerate future)
core/viewmodel.py      loads an event once for the templates
core/stats.py          standings per division and fun stats
core/permissions.py    server-side permission checks
core/views/            public.py (home/play/watch/score/undo), admin.py (everything admin)
core/templates/core/   Django templates (Tailwind + HTMX + Alpine.js)
core/management/commands/seed.py   demo data
core/tests/            scheduler, ranking, pairing and end-to-end view tests
```

## Assumptions

- **Tech choices.** We used Django instead of Next.js, at the client's request. Tailwind, HTMX and Alpine.js replace React, shadcn/ui and Framer Motion. Animations are plain CSS and respect "reduce motion". Validation uses Django forms and checks in each view rather than zod.
- **Code format.** Join codes follow the example `INT-MX-4K7Q`: level, division type, then 4 random characters that make the code unique. The characters skip 0, O, 1 and I so codes are easy to read aloud.
- **League game counts.** In a league, "games vs. each team" and "total games per team" count the whole season, and the preview shows the per-night average. Each division can have its own nightly time block and courts.
- **One game per match.** A match is a single game. The `Score` table already supports more games per match for a future best-of-3.
- **Comeback wins.** Only final scores are stored, so a "comeback win" means a **bounce-back win**: a win right after a loss.
- **Player sign-in.** Players don't need a password. They use the code and pick their name, and their player ID is stored in their Django session. That's quick courtside, but anyone with the code could pick someone else's name. Admins can always correct scores.
- **Placeholder teams.** If an event is published without a roster, the app creates placeholder teams so the schedule exists. Auto-pairing later fills those placeholder teams, so the scheduled games stay in place.
- **Co-admin invites.** Invites are stored by email. They link automatically when that person signs up or logs in. No email is actually sent.
- **Live updates.** Live data refreshes every 10 seconds by polling (HTMX) rather than with server-sent events.
