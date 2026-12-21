import { createRequire } from "node:module"; const { chromium } = createRequire(import.meta.url)("playwright");
const browser = await chromium.launch({ executablePath: "/opt/pw-browsers/chromium" });
const page = await browser.newPage({ viewport: { width: 900, height: 900 } });
const blocked = [];
page.on("console", (m) => { if (/Content Security Policy|Refused to/i.test(m.text())) blocked.push(m.text().slice(0, 300)); });
page.on("pageerror", (e) => blocked.push("pageerror: " + e.message.slice(0, 300)));
await page.goto("http://127.0.0.1:5199/");
await page.waitForFunction(() => document.getElementById("status").textContent !== "loading", null, { timeout: 30000 });
const status = await page.textContent("#status");
const svgs = await page.locator("svg").count();
const styles = await page.evaluate(() => [...document.querySelectorAll("style")].map((s) => s.id || "(no id)"));
const bars = await page.locator("#bar path, #bar rect").count();
// hover first bar for tooltip
const mark = page.locator('#bar path[aria-roledescription="bar"]').first();
let tooltipHTML = null;
const box = await mark.boundingBox();
if (box) { await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2); await page.waitForTimeout(600);
  tooltipHTML = await page.evaluate(() => { return [...document.querySelectorAll("#vg-tooltip-element, .vg-tooltip, [class*=tooltip], [id*=tooltip]")].map((t) => t.id + "|" + t.className + "|" + t.innerHTML.slice(0, 500)); }); }
if (box) await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2); await page.waitForTimeout(300);
const injected = await page.locator('img[src="x"]').count();
const jsLinks = await page.locator("a[href^='javascript:']").count();
const title = await page.title();
const warnings = await page.evaluate(() => window.__warnings);
const dimmed = await page.evaluate(() => [...document.querySelectorAll('#bar path[aria-roledescription="bar"]')].map((p) => p.getAttribute("opacity") ?? p.style.opacity ?? ""));
await page.screenshot({ path: "gate.png", fullPage: true });
console.log(JSON.stringify({ status, dimmed, svgs, bars, styles, tooltipHTML, injected, jsLinks, title, warnings, blocked }, null, 1));
await browser.close();
