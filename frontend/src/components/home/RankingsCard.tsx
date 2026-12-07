"use client";

import Link from "next/link";
import InfoTip from "@/components/InfoTip";
import LinkedRow from "@/components/LinkedRow";
import ScoreMeter from "@/components/ScoreMeter";
import { getChannelsById, type RankedChannel } from "@/lib/api";
import { asset } from "@/lib/asset";
import { channelHref } from "@/lib/routes";
import { CHANNELS } from "./channels";
import { useApi } from "@/lib/use-api";

const NAMES = new Map(CHANNELS.map((c) => [c.id, c.name]));

async function loadChannels(): Promise<RankedChannel[]> {
  return (await getChannelsById(CHANNELS.map((c) => c.id))).items;
}

// Every row is as tall as a two-line name with 12 px above and below, so the rows are even.
const ROW = "h-18 border-b border-navy/10 last:border-0";

export default function RankingsCard() {
  const state = useApi(loadChannels);

  return (
    <section
      aria-labelledby="rankings-heading"
      className="relative rounded-[2rem] border border-navy/15 bg-white px-4 py-8 sm:px-8"
    >
      {/* eslint-disable-next-line @next/next/no-img-element -- decorative */}
      <img
        src={asset("/images/flower_2.webp")}
        alt=""
        aria-hidden="true"
        width={300}
        height={150}
        className="pointer-events-none absolute -top-14 right-8 hidden h-auto w-36 lg:block"
      />

      <h2 id="rankings-heading" className="font-hand text-2xl font-semibold text-navy sm:text-3xl">
        Compare channels
      </h2>

      <p role="status" className="sr-only">
        {state.status === "loading" ? "Loading rankings…" : ""}
      </p>

      {state.status === "error" ? (
        <div className="mt-6 rounded-2xl bg-sky p-6 text-center">
          <p>We couldn’t load the rankings.</p>
          <button
            type="button"
            onClick={state.retry}
            className="mt-3 min-h-11 rounded-full border-2 border-navy px-5 font-semibold text-navy hover:bg-white"
          >
            Try again
          </button>
        </div>
      ) : (
        <table className="mt-6 w-full table-fixed border-collapse" aria-busy={state.status === "loading"}>
          <caption className="sr-only">Popular channels, most stimulating first</caption>
          <colgroup>
            <col className="w-10 sm:w-14" />
            <col />
            <col className="w-16 sm:w-28" />
          </colgroup>
          <thead>
            <tr className="border-b border-navy/15 text-left text-sm text-ink">
              <th scope="col" className="py-2 pr-4 text-right font-semibold sm:pr-5">
                <span aria-hidden="true">#</span>
                <span className="sr-only">Rank</span>
              </th>
              <th scope="col" className="py-2 pr-4 font-semibold sm:pr-6">
                Channel
              </th>
              <th scope="col" className="py-2 font-semibold">
                <span className="flex items-center gap-1">
                  Score
                  {/* Below sm its touch area overlaps "Score", so the narrow column fits it. */}
                  <InfoTip id="score-info" label="About the score" className="-mx-3 -my-3 sm:mx-0">
                    <p>Scores range from 0 to 100. Videos with higher scores are more stimulating.</p>
                  </InfoTip>
                </span>
              </th>
            </tr>
          </thead>
          <tbody>
            {state.status === "success"
              ? state.data.map((c) => <ChannelRow key={c.id} channel={c} />)
              : CHANNELS.map((c) => <SkeletonRow key={c.id} name={c.name} />)}
          </tbody>
        </table>
      )}

      <Link
        href="/rankings?view=channels"
        className="mt-4 inline-flex min-h-11 items-center font-bold text-navy underline decoration-2 underline-offset-4 hover:decoration-sunny"
      >
        See full channel rankings&nbsp;<span aria-hidden="true">→</span>
      </Link>
    </section>
  );
}

const NAME = "line-clamp-2 font-semibold text-navy";

/** While loading: the channel's name, with grey bars for its rank and score. */
function SkeletonRow({ name }: { name: string }) {
  const bar = "block animate-pulse rounded bg-gray-200";
  return (
    <tr className={ROW}>
      <td className="pr-4 align-middle sm:pr-5">
        <span className={`${bar} ml-auto h-4 w-6`} />
      </td>
      <td className="pr-4 align-middle sm:pr-6">
        <span className={NAME}>{name}</span>
      </td>
      <td className="align-middle">
        <span className={`${bar} h-4 w-12 sm:w-16`} />
      </td>
    </tr>
  );
}

function ChannelRow({ channel }: { channel: RankedChannel }) {
  const href = channelHref(channel.id);
  return (
    <LinkedRow href={href} className={ROW}>
      <td className="pr-4 text-right align-middle text-sm font-bold text-ink tabular-nums sm:pr-5 sm:text-base">
        {channel.rank?.toLocaleString("en-US") ?? "–"}
      </td>
      <td className="relative pr-4 align-middle sm:pr-6">
        {/* The name's link covers its cell (LinkedRow handles the rest of the row). */}
        <Link href={href} className={`${NAME} after:absolute after:inset-0 hover:underline`}>
          {NAMES.get(channel.id) ?? channel.name}
        </Link>
      </td>
      <td className="align-middle">
        <ScoreMeter score={channel.score} size="block" />
      </td>
    </LinkedRow>
  );
}
