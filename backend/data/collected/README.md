# The collected dataset

The videos added to the HyperStim dataset since the reference set (16,375 videos, 2015 to August 2026), committed every day by the data bot, as they stood at 23:59:59 UTC the day before. How they're picked: [plan 013](../../../plans/013-growing-dataset.md).

- `<year>.tsv`: the videos added that year, in the order they were added.
- `removed.tsv`: videos taken out because they went offline (`reason`: `gone`, `region`) or no longer fit our collection criteria (`criteria`).
- `channel-names.tsv`: the current name of each channel with videos in the dataset, read from YouTube weekly. The site shows it instead of the channel name in a video's row, which is the name the channel had when the video was collected.
- `excluded-channels.tsv`: channels left out because few of their uploads are made for kids, or they make too few videos we can use, a year or in all (below).
- `CHANGELOG.tsv`: one row a finished day, the newest first (below).
- `growth.svg`, `growth-dark.svg`: the chart in the repo's README.

## CHANGELOG.tsv

The site at the end of each finished day: every count is at 23:59:59 UTC, and the day still running has no row yet. Channels left out for their kids share or their eligible videos a year are counted nowhere, as on the site, using today's list for every row, so a channel that comes or goes changes the past rows too. A channel left out for having under 5 eligible videos in all (from 2026-11-30), or one on the site that is left out for its kids share from the day the 30% note went live (2026-12-02 or later), is different: it counts as taken out on the day it was left out, its videos in `removed_v` and the channel in `removed_ch`, and as added back on the day it returns, so the totals can drop that day and the past rows don't change. Videos taken out for no longer fitting our collection criteria count nowhere either, from the day each was added, so the totals don't drop on the day they were taken out.

| Column | What it counts |
|---|---|
| `date` | the day (UTC) |
| `videos`, `channels` | on the site |
| `ch_ready` | channels not on the site yet, with a video checked and waiting to download |
| `ch_left_out` | channels kept off the site because they don't fit the dataset: under 30% of their checked videos are made for kids (10% until 2026-12-02), or they post under 5 eligible videos a year, or have under 5 in all (the list below), with or without videos |
| `ch_held` | channels on the site that still have uploads to take, but none ready in a year with fewer videos per year than the channel's own average, so the collector skips them for now. Ready means it can be downloaded or checked now; an upload put off for later (a failed download waiting for its retry, a live stream or an unclear answer waiting for its next check) doesn't count, so channels come and go as those come due |
| `ch_yr_2nd` | the thinnest channels: the second smallest of the channels' videos per year, among the channels on the site with an upload left to take that aren't held. A channel's videos per year are its videos on the site over the years (2015 to that day) in which it has an eligible upload, each counted for the part the channel was active (from its first upload; the running year to that day) |
| `ch_yr_med` | the typical channel: the median of the channels' videos per year, over all channels on the site |
| `added_v`, `removed_v` | videos added that day, and taken out because they went offline; also the videos of a channel left out that day for under 5 eligible videos in all or (from the 30% note on) for its kids share, or back that day |
| `new_ch` | channels that got their first video that day, or came back after being left out for under 5 eligible videos in all or (from the 30% note on) for its kids share |
| `removed_ch` | channels that lost their last video on the site that day (it went offline, or the channel was left out for under 5 eligible videos in all or, from the 30% note on, for its kids share) |
| `note` | a change to what the collector picks, or in what order, or to how this file counts, that went live that day; and when `ch_ready`, `ch_left_out`, `ch_held`, `ch_yr_2nd` and `ch_yr_med` aren't from 23:59:59, when they are from |

`ch_ready`, `ch_left_out`, `ch_held`, `ch_yr_2nd` and `ch_yr_med` can't be worked out again later (for the last three, the channels' upload lists keep growing), so the collector records them when it closes a day, just after midnight. They're blank for the days before it started recording them: `ch_yr_2nd` and `ch_yr_med` start on 2026-11-01, worked out from the backup taken at that day's end; `ch_held` starts on the day its note says, and on the days before it back to the oldest backup kept then. Since the collector began keeping a log of who is left out and when, `ch_left_out` is counted from that log at 23:59:59 instead. When they aren't from 23:59:59 (the collector was down at midnight, or the day was recounted from a backup taken just after it), the note says when they're from, e.g. "ch_ready, ch_left_out, ch_held, ch_yr_2nd and ch_yr_med as of 2026-10-27 00:00:41 UTC"; "at the day's last export (time not kept)" marks a day recorded before the time was kept.

## History

Until the day the changelog's note says "Counts end at 23:59:59 UTC" (plan 013), the files were committed as they stood at the commit's time, not at the end of a day:

- 2026-10-28 to 2026-10-30: at 03:00 UTC; 2026-10-31: at 00:49 UTC; then at 23:59:59 UTC until the change was deployed.
- Each commit's newest changelog row was the day still running, so it was partial; the next commit replaced it with the whole day.
- Each commit's message counted the videos added since the commit before, so it covered parts of two days and didn't match a changelog row. The release notes' "Dataset" line read those partial newest rows.
- At the switch: the 00:49 commit on 2026-10-31 already had a (partial) row for 2026-10-31, so the first 00:05 run (2026-11-01) found no new day and committed nothing. The next commit brings in the whole 2026-10-31 row with 2026-11-01's, but its message counts only 2026-11-01.
- `ch_ready` and `ch_out` were recorded at each export, the day's last one standing (time not kept), until days were recounted from backups (above).
- `ch_ready` and `ch_out` for 2026-10-26 to 2026-10-28 were recounted from backups with the kids-share rule, which went live on 2026-10-29; on those days no channel was left out on the site.

Until the note "ch_yr_2nd leaves out held channels, now in ch_held; ch_out is ch_left_out" (plan 013):

- `ch_yr_2nd` counted the held channels too. A row whose `ch_held` is blank still has that count; one with `ch_held` has the count without them (the days just before the note were recounted from the backups).
- `ch_left_out` was named `ch_out`; the note from 2026-10-31 keeps the old name.
- The file also had `ch_1` … `ch_4` and `ch_5plus`: the channels on the site with 1, 2, 3, 4, or 5 or more videos. They were dropped once every channel had 5 or more (from 2026-11-08), so they only repeated `channels`. Earlier commits of this file have them.

Until the note "ch_held also counts channels whose thin years have nothing ready" (plan 013):

- `ch_held` counted only the channels whose years with uploads left were all at or above their average. A channel whose thinner years had only uploads put off for later (a live stream, a failed download waiting for its retry) wasn't held, so it could keep `ch_yr_2nd` low while the collector filled other channels (1.68 on 2026-11-19 and 2026-11-20). The days back to 2026-11-14 were counted again from the backups with the new rule; the rows before keep the old count.

The commits and release notes stay as they were; the changelog's rows in the latest commit are what counts.

## excluded-channels.tsv

The channels left out of the site now, by channel ID, for any of three reasons, judged from 20 checked uploads on. A channel's **kids share** is the share of its checked uploads that YouTube marks as made for kids; under 30 %, it's left out (under 10 % until 2026-12-02). Its **eligible uploads per year** are an estimate of the videos we could use (made for kids, 2 to 60 minutes, not a Short) per year it was active, from the share of its checked uploads that were; under 5, it's left out. Its **eligible uploads in all** are the same estimate not divided by its years (from 2026-11-30); under 5, it's left out, so a young channel joins once it has made enough and a channel whose videos went offline with nothing left to replace them leaves. This one is also judged once all its uploads are checked, if it has fewer than 20. A channel left out goes with its videos. All three are worked out again every time the files are written, so a channel comes back once it's above all three; the file's history shows when one came or went.

| Column | What it is |
|---|---|
| `channel_id`, `channel_title` | the channel |
| `checked` | its uploads whose made-for-kids answer is known (the videos picked for the reference set don't count, since they were picked for being made for kids) |
| `for_kids` | of those, made for kids |
| `kids_pct` | `for_kids` as a percentage of `checked` |
| `per_year` | its estimated eligible uploads per active year |
| `in_all` | its estimated eligible uploads in all (from 2026-11-30) |
| `reason` | `kids_share`, `per_year`, or `both`; `too_few` when it passes those two but has under 5 eligible uploads in all |
| `since` | the day (UTC) it was last left out; for the channels already left out when the collector began logging this, that day: they were left out on or before it |
| `videos` | its videos in the dataset, not shown on the site while it's left out |

Until the note on 2026-11-18 "Earlier rows count them as never added, …" (plan 013):

- The videos taken out for no longer fitting our collection criteria counted until the day they were taken out (2026-11-18), so the files committed before 2026-11-19 show a drop in `videos` that day, counted in `removed_v`. The rows up to 2026-11-18 were recounted the new way by hand once. `ch_ready`, `ch_held`, `ch_yr_2nd` and `ch_yr_med` couldn't be recounted, so up to 2026-11-17 they still include the compilations.
