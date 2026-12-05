import { leastStimulatingVideo, topChannels, topVideos } from "./api";
import type { Page } from "@playwright/test";
import { expect, isPhone, tabTo, test } from "./fixtures";
import { COLLECTED_VIDEO } from "./servers";

/** The ranked list: a table on wider screens, a list on phones. */
function results(page: Page, kind: "Videos" | "Channels" = "Videos") {
  const name = new RegExp(`^${kind}, ranked by`);
  return page.getByRole("table", { name }).or(page.getByRole("list", { name }));
}

test.describe("rankings", () => {
  test("lists the most stimulating video first and opens it", async ({ page, request }) => {
    const [video] = await topVideos(request);
    await page.goto("/rankings/?view=videos");
    const first = results(page).getByRole("link").first();
    await expect(first).toHaveAccessibleName(video.title.replace(/\s+/g, " "));
    await first.click();
    await expect(page.getByRole("heading", { level: 1, name: video.title })).toBeVisible();
  });

  test("least stimulating first puts the least stimulating video at the top", async ({ page, request }) => {
    const video = await leastStimulatingVideo(request);
    await page.goto("/rankings/?view=videos");
    await page.getByRole("button", { name: /^Order:/ }).click();
    await expect(page).toHaveURL(/order=asc/);
    await expect(results(page).getByRole("link", { name: video.title, exact: true })).toBeVisible();
  });

  test("a category narrows the list and is kept in the link", async ({ page }) => {
    await page.goto("/rankings/?view=videos");
    const showing = page.getByText(/^Showing 1–\d+ of /);
    await expect(showing).toHaveText(/ of [\d,]+ videos$/);
    const category = page.getByRole("group", { name: "Category" }).filter({ visible: true });
    // Below `sm` the chips become a select.
    if (await category.isVisible()) {
      await category.getByRole("button", { name: "Music" }).click();
      await expect(category.getByRole("button", { name: "Music" })).toHaveAttribute("aria-pressed", "true");
    } else {
      await page.getByRole("combobox", { name: "Category" }).selectOption({ label: "Music" });
    }
    await expect(page).toHaveURL(/music/);
    await expect(showing).toHaveText(/ of [\d,]+ music videos$/);
    await page.reload();
    await expect(showing).toHaveText(/ of [\d,]+ music videos$/);
  });

  test("search finds a video by its title, by keyboard", async ({ page, request }) => {
    const [video] = await topVideos(request);
    await page.goto("/rankings/?view=videos");
    const search = page.getByRole("searchbox", { name: "Search videos" });
    await tabTo(page, search);
    await page.keyboard.type(video.title);
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/q=/);
    await expect(results(page).getByRole("link", { name: video.title, exact: true })).toBeVisible();
  });

  test("a collected video appears once in All and in each applicable category", async ({ page }) => {
    const query = new URLSearchParams({ q: COLLECTED_VIDEO.id });
    await page.goto(`/rankings/?${query}`);
    const video = results(page).getByRole("link", { name: COLLECTED_VIDEO.title, exact: true });
    await expect(video).toHaveCount(1);
    const chips = page.getByRole("group", { name: "Category" }).filter({ visible: true });
    for (const name of ["Music", "Educational"]) {
      if (await chips.isVisible()) {
        await chips.getByRole("button", { name, exact: true }).click();
      } else {
        await page.getByRole("combobox", { name: "Category" }).selectOption({ label: name });
      }
      await expect(page).toHaveURL(new RegExp(`category%3A${name.toLowerCase()}`));
      await page.reload();
      await expect(page.getByText(new RegExp(`^Showing .* ${name.toLowerCase()} video for this link$`))).toBeVisible();
      await expect(video).toHaveCount(1);
    }
  });

  test("a click anywhere in a table row opens its video", async ({ page, request }) => {
    test.skip(isPhone(), "phones get a list of cards");
    const [video] = await topVideos(request);
    await page.goto("/rankings/?view=videos");
    const row = results(page).getByRole("row").filter({ has: page.getByRole("link", { name: video.title, exact: true }) });
    await row.getByRole("cell").nth(2).click();
    await expect(page.getByRole("heading", { level: 1, name: video.title })).toBeVisible();
  });

  test("the filter highlights stay under their words in a long search", async ({ page }) => {
    await page.goto("/rankings/?view=videos");
    const search = page.getByRole("searchbox", { name: "Search videos" });
    await search.click();
    await page.keyboard.type("a long search for trucks and diggers in the garden after:2024-01-01");
    // The highlights sit in a layer behind the field that scrolls with its text.
    await expect
      .poll(() =>
        search.evaluate((input: HTMLInputElement) => {
          const layer = input.parentElement!.querySelector<HTMLElement>("[aria-hidden] > div")!;
          // Within a pixel: WebKit rounds the two scroll positions differently.
          return [input.scrollLeft > 0, Math.abs(input.scrollLeft - layer.scrollLeft) <= 1];
        }),
      )
      .toEqual([true, true]);
  });

  test("a video link not in the dataset offers its check, and the × clears the search by keyboard", async ({ page }) => {
    // A well-formed ID that isn't in the dataset. The check itself isn't run: it would download the video.
    const id = "zzzzzzzzzz0";
    await page.goto("/rankings/?view=videos");
    const search = page.getByRole("searchbox", { name: "Search videos" });
    await search.fill(`https://www.youtube.com/watch?v=${id}`);
    await expect(page.getByText("This video isn’t in our dataset.")).toBeVisible();
    await expect(page.getByRole("link", { name: "Check this video" })).toHaveAttribute("href", new RegExp(`id=${id}$`));

    await tabTo(page, page.getByRole("button", { name: "Clear search" }));
    await page.keyboard.press("Enter");
    await expect(search).toHaveValue("");
    await expect(search).toBeFocused();
    await expect(page.getByRole("button", { name: "Clear search" })).toHaveCount(0);
    await expect(results(page).getByRole("link").first()).toBeVisible();
  });

  test("opens on channels, switches to videos, and opens a channel", async ({ page, request }) => {
    const [channel] = await topChannels(request);
    await page.goto("/rankings/");
    const view = page.getByRole("group", { name: "Show ranking of" });
    await expect(view.getByRole("button", { name: "Channels" })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByText(/^Showing 1–\d+ of [\d,]+ channels$/)).toBeVisible();
    await view.getByRole("button", { name: "Videos" }).click();
    await expect(page).toHaveURL(/view=videos/);
    await expect(results(page)).toBeVisible();
    await view.getByRole("button", { name: "Channels" }).click();
    await expect(page).toHaveURL(/view=channels/);
    // The most stimulating channel first (the videos stay in view until the channels load).
    const first = results(page, "Channels").getByRole("link").first();
    await expect(first).toHaveAccessibleName(channel.name);
    await first.click();
    await expect(page.getByRole("heading", { level: 1, name: channel.name })).toBeVisible();
  });

  test("an older link to a video, without a view, still opens it among the videos", async ({ page, request }) => {
    const [video] = await topVideos(request);
    await page.goto(`/rankings/?q=${video.id}`);
    await expect(page.getByRole("button", { name: "Videos" })).toHaveAttribute("aria-pressed", "true");
    await expect(results(page).getByRole("link", { name: video.title, exact: true })).toBeVisible();
  });

  test("a measurement column sorts the list by it", async ({ page }) => {
    test.skip(isPhone(), "Phones pick the measurement elsewhere");
    await page.goto("/rankings/?view=videos");
    await page.getByRole("columnheader", { name: "Rapid cutting" }).getByRole("button").click();
    await expect(page.getByRole("table", { name: /ranked by Rapid cutting/ })).toBeVisible();
  });

  test("the column names stay in view while scrolling the table", async ({ page }) => {
    test.skip(isPhone(), "phones get a list of cards");
    await page.goto("/rankings/?view=videos");
    const table = results(page);
    const rows = table.getByRole("row").filter({ has: page.getByRole("link") });
    await rows.last().scrollIntoViewIfNeeded();
    await expect(page.getByRole("columnheader", { name: "Overall" })).toBeInViewport();

    // Each link focused on the way back up shows below the stuck names, not under them.
    const names = page.getByRole("columnheader", { name: "Rapid cutting" });
    await rows.last().getByRole("link").first().focus();
    for (let i = 0; i < 16; i++) {
      await page.keyboard.press("Shift+Tab");
      const [focusTop, namesBottom] = await Promise.all([
        page.evaluate(() => document.activeElement!.getBoundingClientRect().top),
        names.evaluate((th) => th.getBoundingClientRect().bottom),
      ]);
      expect(focusTop, `focused link ${i + 1} below the column names`).toBeGreaterThanOrEqual(namesBottom - 1);
    }

    await names.getByRole("button").click();
    await expect(page.getByRole("table", { name: /ranked by Rapid cutting/ })).toBeVisible();
  });
});
