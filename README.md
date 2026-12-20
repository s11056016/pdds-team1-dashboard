# Revenue Operations Dashboard · Fishing Game Corporation (Team 01)

An interactive Dash dashboard for the **operations team** (primary user: the operations manager) at Fishing Game Corporation, a fictional fishing-game company made up for this course project.

- **Question:** Why did gaming revenue change in the review period, and which VIP tier and channel should the team look at first?
- **Decision:** which VIP tier and channel to investigate or strengthen.

## Run it locally

Requires Python 3.11 or newer.

```bash
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:8050 in a browser.

To rebuild the database (optional; the same seed gives the same data every time):

```bash
python generate_db.py
```

## Deploy on Render

- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn app:server`
- Environment variable: `PYTHON_VERSION` = `3.13.1` (or another 3.11+ version)

`fishing_game.db` is read-only at run time, so it can be committed with the code.

## Files

| File | What it is |
|---|---|
| `app.py` | The dashboard: SQL queries, pandas processing, Plotly charts, Dash layout and callbacks |
| `assets/style.css` | Page styles (Dash loads the `assets` folder automatically) |
| `fishing_game.db` | SQLite database (synthetic data) |
| `generate_db.py` | Script that creates `fishing_game.db` |
| `requirements.txt` | Python packages |

## Data

Synthetic data, 4 Jun – 30 Nov 2026 (the same range as the team's Revenue review page), amounts in game credits.
1,830 players, 146,351 bets.

Tables (third normal form):

| Table | Columns |
|---|---|
| `channels` | `channel_id` PK, `channel_name`, `launch_date`, `description` |
| `vip_tiers` | `vip_tier_id` PK, `tier_name` |
| `players` | `player_id` PK, `vip_tier_id` FK → `vip_tiers`, `join_date` |
| `bets` | `bet_id` PK, `bet_time`, `player_id` FK → `players`, `channel_id` FK → `channels`, `wager`, `payout` |

Every table has a single-column primary key and every other column depends only on that key.
A player's VIP tier is stored in `players`, not in `bets` (no transitive dependency).
Revenue (`wager - payout`) and the bet date are derived, so they are calculated in queries and in the views
`v_bet_detail` and `v_daily_summary` instead of being stored.
`channel_id` belongs to each bet because players bet in more than one channel.

Designed pattern in the data (modelled on real game operations):
- Until 14 Nov, daily revenue moves around 22,000 credits. Weekends, the summer holidays,
  three in-game events in the Event channel (20–26 Jul, 14–20 Sep, 19–25 Oct) and the
  Double Ten long weekend (9–11 Oct) make it go up and down.
- The Festival channel opens on 15 Nov and pays back about 99% of wagers. Part of the Main bets,
  above all from VIP3 and VIP4, move to Festival. Revenue drops to about 17,500 a day
  (−15% for 16–29 Nov vs 2–15 Nov) while active players and bets stay about the same.

## Views and where they are in `app.py`

| View | Callback | Question it answers |
|---|---|---|
| KPI row + headline | `update_header` | Did revenue, active players and bets go up or down? |
| Daily revenue | `update_trend` | When did revenue change, and is it outside the usual range? |
| Revenue by VIP | `update_vip` | Which VIP tier changed most? |
| Revenue change by VIP and channel | `update_heat` | Exactly where was revenue lost? |
| Daily bets by channel | `update_channels` | Zoom in on that channel: how did its bets change day by day? |

Shared controls (one bar above the charts that stays on screen while scrolling): review period with any
start and end date (default: the last two full weeks, 16–29 Nov), a comparison period, VIP segments and channels.

**Comparison period.** *Auto* (default) = the same number of days right before the review period, and it follows the
review period when that changes. The team can also pick its own comparison dates, of any length, as long as they end
before the review period starts — for example an earlier campaign two months ago, which may not have been 7 or 14
days long. The badge then says *Custom · N days*, the custom dates stay when the review period changes, and
**↺ Auto** brings the default back. When the two periods have different lengths, every number and chart compares
**averages per day** (the KPI row, headline, VIP bars, grid and subtitles all say "a day"), because totals of
periods with different lengths are not comparable. The channel chart then hides the days between the two periods,
so they sit side by side.

**Linked charts (cross-filtering).** Every chart is linked to the same focus, so one click changes the whole page:

| Click | Focus | What changes |
|---|---|---|
| A bar in Revenue by VIP | that VIP tier (click more bars to add them) | headline, KPI row, daily revenue, channel chart; the other bars fade |
| A line, or its name, in Daily bets by channel | that channel (click more to add them) | headline, KPI row, daily revenue, VIP bars (counted in that channel only); the other lines fade |
| A cell in the VIP × channel grid | that VIP tier **and** channel | everything above; the other cells fade. Click the same cell again to show everything |

A bar under the filters always says what the page is focused on, with a **Show everything** button.
The VIP and channel chips in the filter bar show the same focus and can be clicked directly.
When the focus includes Festival, the daily mean and usual range only count days since it opened (15 Nov).
In the VIP × channel grid, a black frame shows the focus (VIP rows, channel columns, or the cell you clicked);
before anything is picked, it frames the biggest loss.

**Speed.** The database is read once when the app starts (about 94k rows of day × player × channel), and every
click only filters that table in memory with pandas. All charts are updated by **one** callback, so a click is one
request to the server instead of seven. Figures are built without plotly's per-property checks. While an update is
running, the charts dim and the focus bar says "Updating…". (Render's free plan still sleeps after 15 minutes
without visitors; the first visit after that takes about a minute.)

## Changes made after the TA and instructor feedback

- "Weekly revenue" became **daily revenue**, so a review period never has to end on a full week.
  The chart shows every day in the data,
  and its y-axis starts near the data instead of at zero, so there is no empty space under the line.
- The whole date range is shown and the **selected review period is highlighted** in blue.
- The **comparison period is always the same length** as the review period and is labelled with its
  real dates (for example "2–15 Nov"), not "previous".
- Comparison and review are easy to tell apart: light gray vs blue, plus labelled bars above the time charts
  instead of two similar background shades.
- The **usual range** stays (the middle 80% of days in the 8 weeks right before the review period; the band starts
  at those weeks and continues through the review period), with an "About this chart" explanation that opens only when clicked. A dashed **mean** line
  shows the average day over the whole history (first day to last), named at its right end and explained on hover.
- Default window: the last two full weeks (Monday to Sunday), so both periods have the same weekdays and weekends.
- Page order: KPI row → daily trend → revenue by VIP next to the VIP × channel grid → daily bets by channel.
  The grid comes before the channel chart because the team uses it to find the channel that lost revenue, then
  zooms in on that channel day by day. Each chart has a one-line takeaway under its title.
- Each chart highlights one key point: biggest VIP drop (red band), biggest channel drop (red) and rise (green)
  with the rest in gray, and the biggest loss outlined in the grid. The "Biggest drop" band and the grid's
  biggest-loss frame are only the starting hint: once a VIP tier or channel is picked they give way to the
  selection, and the chart subtitles describe the picked group instead.
- Colours follow the common convention: **red = decrease, green = increase**, always with ▲ ▼ arrows.
- Revenue is the main KPI. Active players and bets sit together in a smaller gray "For context" card with one
  plain sentence on what they mean (for example, players and bets barely changed, so the drop is not about fewer players).
- No AI-generated insight panel; the headline is calculated directly from the data.
- Glossary for game terms (Main, Event, Premium, Practice, Festival, usual range) and a short "Start here" guide.
- A compact page: a short header, a smaller KPI row and shorter charts.
- Linked charts like the reference dashboard: click a VIP bar, a channel line or a grid cell and every other
  chart, the headline and the KPI row update to that group (see the table above).
- Every chart names both periods with their dates (for example "Comparison · 2–15 Nov", "Review · 16–29 Nov").
- A clean product-dashboard style: white cards, hairline borders, one accent colour; players and bets stay gray so
  revenue stands out.
- Every chart has a "Show the numbers" table.
