import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { getChannelsById, type RankedChannel } from "@/lib/api";
import { expectNoAxeViolations } from "@/test/axe";
import { CHANNELS } from "./channels";
import RankingsCard from "./RankingsCard";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

vi.mock("@/lib/api", () => ({ getChannelsById: vi.fn() }));

const [cocomelon, babyShark, disneyKids, msRachel, pingu] = CHANNELS.map((c) => c.id);

const channel = (id: string, rank: number, score: number): RankedChannel => ({
  id,
  // The API's name; the card shows its own copy.
  name: `API name of ${id}`,
  score,
  videoCount: 12,
  rank,
  features: [],
});

// As the API answers: in rank order, here with Disney Kids above Baby Shark.
const answer = [
  channel(cocomelon, 72, 80.6),
  channel(disneyKids, 150, 66.2),
  channel(babyShark, 197, 63.4),
  channel(msRachel, 490, 27.4),
  channel(pingu, 538, 20.4),
];

beforeEach(() => {
  push.mockReset();
  vi.mocked(getChannelsById)
    .mockReset()
    .mockResolvedValue({ items: answer, total: answer.length, asOf: "2026-12-07T00:00:00Z" });
});

const rows = (table: HTMLElement) =>
  Array.from(table.querySelectorAll("tbody tr"), (row) =>
    Array.from(row.querySelectorAll("td"), (cell) => cell.textContent),
  );

async function loadedTable() {
  const table = await screen.findByRole("table", { name: "Popular channels, most stimulating first" });
  await waitFor(() => expect(table).toHaveAttribute("aria-busy", "false"));
  return table;
}

describe("RankingsCard", () => {
  it("asks for the five channels once, by ID", async () => {
    render(<RankingsCard />);
    await loadedTable();
    expect(getChannelsById).toHaveBeenCalledTimes(1);
    expect(getChannelsById).toHaveBeenCalledWith([cocomelon, babyShark, disneyKids, msRachel, pingu]);
  });

  it("lists the channels in the API's rank order, with their real ranks and scores", async () => {
    render(<RankingsCard />);
    expect(rows(await loadedTable())).toEqual([
      ["72", "CoComelon JJ's Animal Time - Nursery Rhymes", "81"],
      ["150", "Disney Kids", "66"],
      ["197", "Baby Shark - Pinkfong Kids’ Songs & Stories", "63"],
      ["490", "Ms Rachel - Toddler Learning Videos", "27"],
      ["538", "Pingu - Official Channel", "20"],
    ]);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("Compare channels");
  });

  it("leaves out a channel the API no longer has", async () => {
    vi.mocked(getChannelsById).mockResolvedValue({
      items: answer.filter((c) => c.id !== disneyKids),
      total: 4,
      asOf: "2026-12-07T00:00:00Z",
    });
    render(<RankingsCard />);
    const table = await loadedTable();
    expect(rows(table)).toHaveLength(4);
    expect(within(table).queryByText("Disney Kids")).not.toBeInTheDocument();
  });

  it("opens a channel's page from a click anywhere in its row; the name's link covers its cell", async () => {
    const user = userEvent.setup();
    render(<RankingsCard />);
    const table = await loadedTable();
    const name = within(table).getByRole("link", { name: "Pingu - Official Channel" });
    expect(name).toHaveAttribute("href", `/channel?id=${pingu}`);
    // Safari ignores `relative` on a row, so the link would cover the whole card instead.
    expect(name.closest("td")).toHaveClass("relative");
    expect(table.querySelector("tr.relative")).toBeNull();

    await user.click(within(name.closest("tr")!).getAllByRole("cell")[0]);
    expect(push).toHaveBeenCalledWith(`/channel?id=${pingu}`);
  });

  it("shows the score as one block below sm and the full meter from sm", async () => {
    render(<RankingsCard />);
    const table = await loadedTable();
    const score = within(table).getByText("20").parentElement!;
    const [block, meter] = Array.from(score.querySelectorAll("[data-filled]"));
    expect(block).toHaveClass("sm:hidden", "bg-sky-blue");
    expect(meter).toHaveClass("hidden", "sm:flex");
  });

  it("links to the full channel rankings", async () => {
    render(<RankingsCard />);
    expect(screen.getByRole("link", { name: "See full channel rankings" })).toHaveAttribute(
      "href",
      "/rankings?view=channels",
    );
  });

  it("explains the score in an info popup next to the Score header", async () => {
    const user = userEvent.setup();
    render(<RankingsCard />);
    const text = await screen.findByText(/Videos with higher scores are more stimulating/);

    expect(text).not.toBeVisible();
    await user.hover(screen.getByRole("button", { name: "About the score" }));
    expect(text).toBeVisible();
  });

  it("shows the names in a busy table with loading text while loading", () => {
    vi.mocked(getChannelsById).mockReturnValue(new Promise(() => {}));
    render(<RankingsCard />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading rankings…");
    const table = screen.getByRole("table");
    expect(table).toHaveAttribute("aria-busy", "true");
    expect(rows(table).map((r) => r[1])).toEqual(CHANNELS.map((c) => c.name));
  });

  it("shows an error with a retry that reloads", async () => {
    const user = userEvent.setup();
    vi.mocked(getChannelsById).mockRejectedValueOnce(new Error("down"));
    render(<RankingsCard />);

    expect(await screen.findByText("We couldn’t load the rankings.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Try again" }));

    expect(await screen.findByRole("link", { name: "Pingu - Official Channel" })).toBeInTheDocument();
  });

  it("has no accessibility violations, loaded, while loading, or on an error", async () => {
    const first = render(<RankingsCard />);
    await loadedTable();
    await expectNoAxeViolations();
    first.unmount();

    vi.mocked(getChannelsById).mockReturnValueOnce(new Promise(() => {}));
    const second = render(<RankingsCard />);
    await expectNoAxeViolations();
    second.unmount();

    vi.mocked(getChannelsById).mockRejectedValueOnce(new Error("down"));
    render(<RankingsCard />);
    await screen.findByText("We couldn’t load the rankings.");
    await expectNoAxeViolations();
  });
});
