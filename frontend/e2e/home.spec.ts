import { CHANNELS } from "../src/components/home/channels";
import { channelsById, searchChannels, topVideos } from "./api";
import { ANALYZED } from "./backend";
import { expect, tabTo, test } from "./fixtures";

test.describe("home", () => {
  test("checking a dataset video by its link opens its page, by keyboard", async ({ page, request }) => {
    const [video] = await topVideos(request);
    await page.goto("/");
    const field = page.getByRole("textbox", { name: "YouTube link or video ID" });
    await tabTo(page, field);
    await page.keyboard.type(`https://www.youtube.com/watch?v=${video.id}&t=42s`);
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(`/video/?id=${video.id}`);
    await expect(page.getByRole("heading", { level: 1, name: video.title })).toBeVisible();
  });

  test("a finished live check opens with its score", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("textbox", { name: "YouTube link or video ID" }).fill(`youtu.be/${ANALYZED.id}`);
    await page.getByRole("button", { name: "Check video" }).click();
    await expect(page.getByRole("heading", { level: 1, name: ANALYZED.title })).toBeVisible();
    await expect(page.getByText(/^Stimulation score \d+ out of 100$/)).toBeVisible();
    // Its channel isn't in the dataset, so it has no page to link to.
    await expect(page.getByText(ANALYZED.channel)).toBeVisible();
    await expect(page.getByRole("link", { name: ANALYZED.channel })).toHaveCount(0);
  });

  test("a link pasted before the page's script ran still opens its video", async ({ page }) => {
    // The scripts wait until the link is in the field, as on a slow phone.
    let release = () => {};
    const pasted = new Promise<void>((resolve) => (release = resolve));
    await page.route(/\/_next\/static\/chunks\/.*\.js$/, async (route) => {
      await pasted;
      await route.continue();
    });
    await page.goto("/", { waitUntil: "domcontentloaded" });
    const field = page.getByRole("textbox", { name: "YouTube link or video ID" });
    await field.fill(`youtu.be/${ANALYZED.id}`);
    release();
    // Clicked once React has taken the field over (before, the browser would submit the form itself).
    await field.evaluate((el) => new Promise<void>((resolve) => {
      const check = () => (Object.keys(el).some((k) => k.startsWith("__reactProps")) ? resolve() : setTimeout(check, 50));
      check();
    }));
    await page.getByRole("button", { name: "Check video" }).click();
    await expect(page.getByRole("heading", { level: 1, name: ANALYZED.title })).toBeVisible();
  });

  test("a link that isn't YouTube's shows an error at the field", async ({ page }) => {
    await page.goto("/");
    const field = page.getByRole("textbox", { name: "YouTube link or video ID" });
    await field.fill("https://example.com/watch?v=nothing");
    await page.getByRole("button", { name: "Check video" }).click();
    await expect(field).toHaveAttribute("aria-invalid", "true");
    await expect(field).not.toHaveAccessibleDescription("");
    await expect(page).toHaveURL("/");
  });

  test("the channel card lists the familiar channels with the ranks the rankings page shows", async ({ page, request }) => {
    // The test dataset is the reference set: some of the five joined later, so they're left out.
    const listed = await channelsById(request, CHANNELS.map((c) => c.id));
    expect(listed.length).toBeGreaterThan(0);
    expect(listed.length).toBeLessThan(CHANNELS.length);
    await page.goto("/");
    const card = page.getByRole("region", { name: "Compare channels" });
    const rows = card.getByRole("table").getByRole("row");
    await expect(rows).toHaveCount(listed.length + 1);
    for (const [i, channel] of listed.entries()) {
      // The same rank as the channel's row on the rankings page (a search for its ID keeps it).
      const [onRankings] = await searchChannels(request, channel.id);
      expect(channel.rank).toBe(onRankings.rank);
      const name = CHANNELS.find((c) => c.id === channel.id)!.name;
      await expect(rows.nth(i + 1).getByRole("cell").first()).toHaveText(String(channel.rank));
      await expect(rows.nth(i + 1).getByRole("link", { name })).toHaveAttribute("href", /\/channel\/?\?id=/);
    }
    await card.getByRole("link", { name: "See full channel rankings" }).click();
    await expect(page).toHaveURL(/\/rankings\/?\?view=channels$/);
    await expect(page.getByRole("button", { name: "Channels" })).toHaveAttribute("aria-pressed", "true");
  });

  test("the check card links to the video rankings", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("link", { name: "See full video rankings" }).click();
    await expect(page).toHaveURL(/\/rankings\/?\?view=videos$/);
    await expect(page.getByRole("button", { name: "Videos" })).toHaveAttribute("aria-pressed", "true");
  });

  test("on a phone the check button shows only its arrow, beside the field", async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await page.goto("/");
    const button = page.getByRole("button", { name: "Check video" });
    await expect(button).toHaveText("→", { useInnerText: true });
    // Measured together, once the page has settled (the hero's numbers load above them).
    const [field, box] = await page.evaluate(() => {
      const rect = (el: Element | null) => el!.getBoundingClientRect().toJSON() as DOMRect;
      const input = document.querySelector('input[inputmode="url"]');
      return [rect(input), rect(input!.parentElement!.querySelector("button"))];
    });
    expect(Math.abs(box.y - field.y)).toBeLessThan(2);
    expect(box.x).toBeGreaterThan(field.x + field.width);
  });

  test("the hero counts the dataset", async ({ page }) => {
    await page.goto("/");
    // The numbers count up; wait for the final ones.
    await expect(page.getByText(/Explore and compare [\d,]+ videos from [\d,]+ channels/)).toBeVisible();
  });

  test("the new channels badge opens the Channels tab with only those channels, by keyboard", async ({ page }) => {
    // The test dataset is the reference set alone, added on its date (2026-09-01): two days later,
    // it's all new in the past week.
    await page.clock.setFixedTime(new Date("2026-09-03T12:00:00"));
    await page.goto("/");
    const badge = page.getByRole("link", { name: /^[\d,]+ channels added in the past week$/ });
    await expect(page.getByRole("link", { name: /^[\d,]+ videos added in the past week$/ })).toBeVisible();
    await expect(page.getByText("added in the past week", { exact: true })).toBeVisible();
    await tabTo(page, badge);
    const count = (await badge.getAttribute("aria-label"))!.split(" ")[0];
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/rankings\/?\?view=channels&q=added%3A%3E2026-08-27$/);
    await expect(page.getByRole("button", { name: "Channels" })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("searchbox")).toHaveValue("added:>2026-08-27");
    await expect(page.getByText(new RegExp(`^Showing 1–25 of ${count} channels`))).toBeVisible();
  });
});
