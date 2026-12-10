// Records the chat page (index.html) answering one scenario's questions.
// Usage: node record.js <scenario>   (scenarios are listed below; output goes to videos/<scenario>.webm)
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const xray = "data:image/png;base64," + fs.readFileSync(path.join(__dirname, "chest-xray.png")).toString("base64");

const SCENARIOS = {
  "01-stroke-and-chest-xray": [
    { text: "In brief: what are the warning signs of a stroke, and what should someone do right away?" },
    { text: "Here is a chest X-ray. Describe it briefly. Is anything abnormal?", image: xray },
  ],
  "02-labs-drugs-and-patient-education": [
    { text: "In 4 short sentences: my fasting glucose is 118 mg/dL and my HbA1c is 6.1%. What does that mean, in plain language?" },
    { text: "Briefly: is it safe to take ibuprofen regularly while on lisinopril for blood pressure?" },
    { text: "Explain atrial fibrillation to a patient in three simple sentences." },
  ],
};

(async () => {
  const name = process.argv[2];
  const questions = SCENARIOS[name];
  if (!questions) throw new Error(`scenario must be one of: ${Object.keys(SCENARIOS).join(", ")}`);

  const browser = await chromium.launch();
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 },
    recordVideo: { dir: path.join(__dirname, "videos", "raw"), size: { width: 1280, height: 800 } },
  });
  const page = await context.newPage();
  await page.goto("http://127.0.0.1:8090/index.html");
  await page.waitForTimeout(1500);

  for (const [i, q] of questions.entries()) {
    if (q.image) await page.evaluate((u) => window.attachImage(u), q.image);
    await page.click("#q");
    await page.keyboard.type(q.text, { delay: 35 });
    await page.waitForTimeout(400);
    await page.click("button");
    await page.waitForFunction((k) => window.done >= k, i + 1, { timeout: 600000 });
    await page.waitForTimeout(2500);
  }

  await context.close();
  await page.video().saveAs(path.join(__dirname, "videos", `${name}.webm`));
  await page.video().delete();
  await browser.close();
})();
