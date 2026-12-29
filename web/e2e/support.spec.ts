import { expect, test, type Page } from "@playwright/test";

// The support chat, with the real agent service and a model that follows fixed rules (agent/tests/scripted.py).
const API = process.env.VITE_API_URL ?? "http://localhost:8080";
test.skip(!process.env.VITE_AGENT_URL, "The support agent isn't running");

/** A new customer with one booking: Aarav's other bookings belong to other tests. */
async function customerWithBooking(page: Page) {
  const call = async (method: "get" | "post", path: string, token?: string, data?: object) => {
    const headers = token ? { Authorization: `Bearer ${token}` } : undefined;
    const response = await page.request[method](`${API}/api/v1${path}`, { headers, data });
    expect(response.ok(), `${path}: ${response.status()}`).toBeTruthy();
    return response.json();
  };
  const account = { email: `chat.${Date.now()}@example.com`, password: "a-long-password", fullName: "Chat Customer", role: "customer" };
  const { accessToken: token } = await call("post", "/auth/register", undefined, account);
  const place = { areaId: 1, street: "1, Test Road", latitude: 20 + Math.random(), longitude: 75 + Math.random(), label: "Home", houseNo: "1" };
  const [{ locationId }] = await call("post", "/me/addresses", token, place);
  const from = new Date(Date.now() + 7 * 86_400_000).toISOString().slice(0, 10);
  const slots = await call("get", `/providers/1/slots?from=${from}&days=14&minutes=60`);
  const items = [{ serviceId: 1, variantId: 1, quantity: 1 }];
  const booking = await call("post", "/bookings", token, { providerId: 1, locationId, scheduledStart: slots[0].start, items });
  await page.addInitScript((value) => localStorage.setItem("sevak.token", value), token);
  return { id: booking.bookingId as number, freeLater: slots.at(-1).start as string };
}

async function ask(page: Page, text: string) {
  await page.getByLabel("Your message").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
}

test("the assistant prepares a move, and only the customer's button makes it", async ({ page }) => {
  const booking = await customerWithBooking(page);
  await page.goto(`/bookings/${booking.id}`);
  await expect(page.getByText("Waiting for reply").first()).toBeVisible();
  await page.getByRole("button", { name: "Help" }).click();

  await ask(page, `Move booking ${booking.id} to ${booking.freeLater}`);
  const card = page.getByRole("region", { name: "Move this booking?" });
  await expect(card.getByText("₹200.00, no change")).toBeVisible();

  // Typing yes isn't pressing the button.
  await ask(page, "yes");
  await expect(page.getByText("How can I help?")).toBeVisible();
  await expect(card.getByRole("button", { name: "Move booking" })).toBeVisible();

  await card.getByRole("button", { name: "Move booking" }).dblclick();
  await expect(card.getByRole("status")).toHaveText(/is now on/);

  // The page behind the chat is up to date, and the chat survives a reload.
  await page.reload();
  await expect(page.getByText(/^Moved to /)).toHaveCount(1);
  await page.getByRole("button", { name: "Help" }).click();
  await expect(page.getByRole("region", { name: "Move this booking?" }).getByRole("status")).toHaveText(/is now on/);
});

test("closing a card changes nothing, and a new one can cancel", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 740 });
  const booking = await customerWithBooking(page);
  await page.goto(`/bookings/${booking.id}`);
  await page.getByRole("button", { name: "Help" }).click();

  const cards = page.getByRole("region", { name: "Cancel this booking?" });
  await ask(page, `Cancel booking ${booking.id}`);
  await cards.getByRole("button", { name: "Not now" }).click();
  await expect(cards.getByRole("status")).toHaveText("Closed. Nothing was changed.");

  await ask(page, `Please cancel booking ${booking.id}`);
  await cards.last().getByRole("button", { name: "Cancel booking" }).click();
  await expect(cards.last().getByRole("status")).toHaveText(/is cancelled/);

  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  await page.getByRole("button", { name: "Close" }).click();
  await expect(page.getByText("Cancelled").first()).toBeVisible();
});
