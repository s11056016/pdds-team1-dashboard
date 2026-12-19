"""
generate_db.py - synthetic SQLite database for the Fishing Game Revenue Review dashboard

Run:
    python generate_db.py              -> writes fishing_game.db next to this script
    python generate_db.py my_data.db   -> writes to my_data.db

The same seed gives the same data every time, so any displayed value can be re-checked.

Designed data story (synthetic data, amounts in game credits)
- Dates: 4 Jun 2026 to 30 Nov 2026 (the same range as the team's Revenue review page).
- Gaming revenue = wager - payout. Main, Event, Premium and Practice keep about 5% of wagers.
- Until 14 Nov: daily revenue moves around 22,000 credits. Weekends, the summer holidays,
  three in-game events (Event channel) and the Double Ten long weekend make it go up and down.
- 15 Nov: the Festival channel launches. Part of the Main bets move to Festival,
  above all from VIP3 and VIP4 players. Festival pays back about 99% of wagers,
  so it keeps almost nothing. Daily revenue drops to about 18,000 credits (about 12%
  below 2-15 Nov) while the number of players and bets stays about the same.
- Suggested windows: review 16-29 Nov vs comparison 2-15 Nov (two full weeks each).

Tables (3NF)
    channels  (channel_id PK, channel_name, launch_date, description)
    vip_tiers (vip_tier_id PK, tier_name)
    players   (player_id PK, vip_tier_id FK -> vip_tiers, join_date)
    bets      (bet_id PK, bet_time, player_id FK -> players, channel_id FK -> channels, wager, payout)
Views
    v_bet_detail     one row per bet, names joined in, bet_date and revenue added
    v_daily_summary  one row per day: wagering, payout, revenue, bets, active players
"""

import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

SEED = 2026
START = date(2026, 6, 4)
END = date(2026, 11, 30)
FESTIVAL_LAUNCH = date(2026, 11, 15)

# channel_id: (name, launch date, payback share of wagers, description)
CHANNELS = {
    1: ("Main", "2024-01-01", 0.95, "Regular game rooms, open all year"),
    2: ("Event", "2024-01-01", 0.95, "Limited-time event rooms"),
    3: ("Premium", "2024-06-01", 0.95, "High-stake rooms for VIP players"),
    4: ("Practice", "2024-01-01", 0.95, "Low-stake rooms for learning the game"),
    5: ("Festival", FESTIVAL_LAUNCH.isoformat(), 0.99, "Festival event rooms with a high payback rate, from 15 Nov 2026"),
}
# vip_tier_id: (name, players, daily active chance, bets per active day, mean wager,
#               channel weights for Main, Event, Premium, Practice,
#               share of Main bets that move to Festival after launch)
TIERS = {
    0: ("VIP0", 1000, 0.08, 2, 250, [0.45, 0.20, 0.05, 0.30], 0.15),
    1: ("VIP1", 500, 0.12, 3, 390, [0.50, 0.20, 0.10, 0.20], 0.15),
    2: ("VIP2", 250, 0.16, 4, 600, [0.50, 0.22, 0.15, 0.13], 0.40),
    3: ("VIP3", 50, 0.60, 5, 735, [0.55, 0.20, 0.18, 0.07], 0.55),
    4: ("VIP4", 30, 0.70, 6, 825, [0.55, 0.20, 0.22, 0.03], 0.55),
}
# Share of bets in each hour of the day (busy in the evening)
HOUR_WEIGHTS = np.array([3, 2, 1, 1, 1, 1, 1, 2, 3, 4, 4, 5,
                         6, 5, 5, 5, 6, 7, 8, 10, 12, 12, 10, 6], dtype=float)
HOUR_WEIGHTS /= HOUR_WEIGHTS.sum()


# Real-world style calendar: in-game events, summer holidays and a national holiday
EVENT_WEEKS = [  # limited-time events in the Event channel
    (date(2026, 7, 20), date(2026, 7, 26)),   # summer event
    (date(2026, 9, 14), date(2026, 9, 20)),   # autumn event
    (date(2026, 10, 19), date(2026, 10, 25)), # Halloween event
]
HOLIDAYS = [(date(2026, 10, 9), date(2026, 10, 11))]  # Double Ten long weekend


def in_ranges(day: date, ranges) -> bool:
    return any(a <= day <= b for a, b in ranges)


def day_wave(day: date) -> float:
    """How busy a day is compared with normal: small waves, summer, events and holidays."""
    t = (day - START).days
    busy = 1 + 0.04 * np.sin(2 * np.pi * t / 35 + 0.5) + 0.02 * np.sin(2 * np.pi * t / 12)
    if day.month in (7, 8):
        busy *= 1.05   # summer holidays
    if in_ranges(day, EVENT_WEEKS):
        busy *= 1.10   # events bring players back
    if in_ranges(day, HOLIDAYS):
        busy *= 1.08
    return busy


def make_players(rng):
    players = []
    pid = 1
    for tier, spec in TIERS.items():
        for _ in range(spec[1]):
            join = date(2025, 1, 1) + timedelta(days=int(rng.integers(0, (START - date(2025, 1, 1)).days)))
            players.append((pid, tier, join))
            pid += 1
    return players


def make_bets(rng, players):
    rows = []
    by_tier = {t: [p for p in players if p[1] == t] for t in TIERS}
    day = START
    while day <= END:
        festival_open = day >= FESTIVAL_LAUNCH
        weekend = day.weekday() >= 5
        midnight = datetime(day.year, day.month, day.day)
        for tier, members in by_tier.items():
            _, n, active_p, bets_mean, wager_mean, ch_w, move_share = TIERS[tier]
            # How many players of this tier play today (small day-to-day wobble)
            factor = day_wave(day) * rng.normal(1.0, 0.03) * (1.06 if weekend else 1.0)
            n_active = min(n, max(1, int(round(n * active_p * factor))))
            event_week = in_ranges(day, EVENT_WEEKS)
            for idx in rng.choice(n, size=n_active, replace=False):
                pid = members[idx][0]
                rows.extend(player_day_bets(rng, pid, midnight, festival_open, event_week,
                                            bets_mean, wager_mean, ch_w, move_share))
        day += timedelta(days=1)
    rows.sort(key=lambda r: (r[0], r[1]))
    return [(i + 1,) + r for i, r in enumerate(rows)]


def player_day_bets(rng, pid, midnight, festival_open, event_week, bets_mean, wager_mean, ch_w, move_share):
    """All bets one player places on one day."""
    out = []
    n_bets = max(1, int(round(rng.normal(bets_mean, bets_mean * 0.10))))
    for _ in range(n_bets):
        channel = int(rng.choice(4, p=ch_w)) + 1
        if festival_open and channel == 1 and rng.random() < move_share:
            channel = 5  # this Main bet now happens in Festival
        elif event_week and channel == 1 and rng.random() < 0.30:
            channel = 2  # during an event week some Main bets happen in Event rooms
        wager = wager_mean * np.exp(rng.normal(0, 0.35) - 0.35 ** 2 / 2)
        wager = max(10, int(round(wager / 10.0)) * 10)
        payout = max(0, int(round(wager * rng.normal(CHANNELS[channel][2], 0.03))))
        seconds = int(rng.choice(24, p=HOUR_WEIGHTS)) * 3600 + int(rng.integers(0, 3600))
        bet_time = midnight + timedelta(seconds=seconds)
        out.append((bet_time.strftime("%Y-%m-%d %H:%M:%S"), pid, channel, wager, payout))
    return out


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE channels (
    channel_id   INTEGER PRIMARY KEY,
    channel_name TEXT NOT NULL UNIQUE,
    launch_date  TEXT NOT NULL,              -- YYYY-MM-DD
    description  TEXT NOT NULL
);

CREATE TABLE vip_tiers (
    vip_tier_id INTEGER PRIMARY KEY,         -- 0 (lowest) to 4 (highest)
    tier_name   TEXT NOT NULL UNIQUE
);

CREATE TABLE players (
    player_id   INTEGER PRIMARY KEY,
    vip_tier_id INTEGER NOT NULL REFERENCES vip_tiers(vip_tier_id),
    join_date   TEXT NOT NULL                -- YYYY-MM-DD
);

CREATE TABLE bets (
    bet_id     INTEGER PRIMARY KEY,          -- one row per bet
    bet_time   TEXT NOT NULL,                -- YYYY-MM-DD HH:MM:SS
    player_id  INTEGER NOT NULL REFERENCES players(player_id),
    channel_id INTEGER NOT NULL REFERENCES channels(channel_id),
    wager      INTEGER NOT NULL CHECK (wager > 0),    -- credits bet
    payout     INTEGER NOT NULL CHECK (payout >= 0)   -- credits paid back
);

CREATE INDEX idx_bets_time    ON bets(bet_time);
CREATE INDEX idx_bets_player  ON bets(player_id);
CREATE INDEX idx_bets_channel ON bets(channel_id);

CREATE VIEW v_bet_detail AS
SELECT b.bet_id,
       b.bet_time,
       DATE(b.bet_time)    AS bet_date,
       b.player_id,
       v.tier_name,
       c.channel_name,
       b.wager,
       b.payout,
       b.wager - b.payout  AS revenue
FROM bets b
JOIN players   p ON p.player_id   = b.player_id
JOIN vip_tiers v ON v.vip_tier_id = p.vip_tier_id
JOIN channels  c ON c.channel_id  = b.channel_id;

CREATE VIEW v_daily_summary AS
SELECT DATE(bet_time)            AS bet_date,
       SUM(wager)                AS wagering,
       SUM(payout)               AS payout,
       SUM(wager - payout)       AS revenue,
       COUNT(*)                  AS bets,
       COUNT(DISTINCT player_id) AS active_players
FROM bets
GROUP BY DATE(bet_time);
"""


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("fishing_game.db")
    if out.exists():
        out.unlink()
    rng = np.random.default_rng(SEED)
    players = make_players(rng)
    bets = make_bets(rng, players)

    con = sqlite3.connect(out)
    con.executescript(SCHEMA)
    con.executemany("INSERT INTO channels VALUES (?, ?, ?, ?)",
                    [(cid, n, d, desc) for cid, (n, d, _, desc) in CHANNELS.items()])
    con.executemany("INSERT INTO vip_tiers VALUES (?, ?)", [(t, s[0]) for t, s in TIERS.items()])
    con.executemany("INSERT INTO players VALUES (?, ?, ?)",
                    [(pid, tier, join.isoformat()) for pid, tier, join in players])
    con.executemany("INSERT INTO bets VALUES (?, ?, ?, ?, ?, ?)", bets)
    con.commit()
    con.execute("VACUUM")
    con.close()
    print(f"Wrote {out} with {len(players)} players and {len(bets)} bets")


if __name__ == "__main__":
    main()
