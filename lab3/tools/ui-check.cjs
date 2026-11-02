// Own-application integration test; uses an isolated fixture database.
const { chromium } = require(
  process.env.PLAYWRIGHT_MODULE ||
    "C:/Users/26545/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright",
);
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const root = path.resolve(__dirname, "..");
const fixture = process.argv[2];
if (!fixture)
  throw new Error("Pass the same fixture directory used by ui-fixture.py");
const output = path.join(root, "checks", "screenshots");
fs.mkdirSync(output, { recursive: true });

(async () => {
  const browser = await chromium.launch({
    headless: true,
    executablePath:
      process.env.BROWSER_PATH ||
      "C:/Program Files/Google/Chrome/Application/chrome.exe",
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 1000 },
    locale: "zh-CN",
  });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("dialog", (dialog) =>
    dialog.accept(dialog.type() === "prompt" ? "测试审核通过" : undefined),
  );
  const steps = [];
  const record = (text) => {
    steps.push(text);
    console.log("PASS " + text);
  };
  const shot = (name) =>
    page.screenshot({ path: path.join(output, name + ".png"), fullPage: true });
  async function waitHeading(name) {
    await page.getByRole("heading", { name, exact: true }).waitFor();
  }
  async function login(account) {
    if (await page.getByRole("button", { name: "退出登录" }).count()) {
      await page.getByRole("button", { name: "退出登录" }).click();
    }
    await page.getByLabel("账号", { exact: true }).fill(account);
    await page.getByLabel("密码", { exact: true }).fill("Lab3-demo-2026");
    await page.getByRole("button", { name: "登录工作台 →" }).click();
    await page.getByRole("button", { name: "退出登录" }).waitFor();
  }
  async function register() {
    await page
      .getByRole("button", { name: /立即报名|登记候补/ })
      .first()
      .click();
    await page.getByRole("status").filter({ hasText: /可在/ }).waitFor();
  }
  try {
    await page.goto(process.env.UI_URL || "http://127.0.0.1:8084");
    await waitHeading("登录集会");
    await shot("01-login");
    record("登录页可用");
    await login("alice");
    await waitHeading("发现下一场相聚");
    await shot("02-events");
    await register();
    record("参与者真实报名");
    await page.getByRole("button", { name: "我的报名与凭证" }).click();
    await page.locator(".credential").waitFor();
    const aliceCredential = await page
      .locator(".credential")
      .first()
      .innerText();
    await page.reload();
    await page.getByRole("button", { name: "我的报名与凭证" }).click();
    await page.locator(".credential").waitFor();
    assert.equal(
      await page.locator(".credential").first().innerText(),
      aliceCredential,
    );
    record("刷新后会话与报名持久化");
    await shot("03-credential");
    await login("bob");
    await register();
    await login("carol");
    await register();
    await page.getByRole("button", { name: "我的报名与凭证" }).click();
    await page.getByText("候补中", { exact: true }).waitFor();
    record("满额候补");
    await login("alice");
    await page.getByRole("button", { name: "我的报名与凭证" }).click();
    await page.getByRole("button", { name: "取消报名", exact: true }).click();
    await page.getByText("已取消", { exact: true }).waitFor();
    record("本人取消报名");
    await login("carol");
    await page.getByRole("button", { name: "我的报名与凭证" }).click();
    await page.getByText("已报名", { exact: true }).waitFor();
    const credential = await page.locator(".credential").first().innerText();
    await shot("04-promoted");
    record("FIFO候补自动递补");
    await page.getByRole("button", { name: "通知中心" }).click();
    await page.getByRole("button", { name: "模拟发送失败" }).first().click();
    await page.getByText("发送失败", { exact: true }).waitFor();
    await page.getByRole("button", { name: "补发站内信" }).click();
    await page.getByText("已投递", { exact: true }).waitFor();
    record("通知失败与补发");
    await shot("05-notifications");
    await login("organizer");
    await waitHeading("我的活动");
    await shot("06-organizer");
    await page.getByRole("button", { name: "名单与统计", exact: true }).click();
    await page
      .getByLabel("活动", { exact: true })
      .selectOption({ label: "校园创意交流夜" });
    await page.getByRole("button", { name: "查看", exact: true }).click();
    await page.getByRole("heading", { name: /报名名单/ }).waitFor();
    await shot("07-roster");
    await page.getByLabel("状态", { exact: true }).selectOption("registered");
    await page.getByRole("button", { name: "查看", exact: true }).click();
    const downloadEvent = page.waitForEvent("download");
    await page.getByRole("button", { name: "导出 CSV" }).click();
    const download = await downloadEvent;
    const downloadPath = path.join(fixture, "roster.csv");
    await download.saveAs(downloadPath);
    const csv = fs.readFileSync(downloadPath, "utf8");
    assert(
      csv.includes("bob") && csv.includes("carol") && !csv.includes("alice"),
    );
    record("筛选名单与完整CSV下载");
    await page.getByRole("button", { name: "我的活动", exact: true }).click();
    await page.getByRole("button", { name: "＋ 创建活动" }).click();
    await page
      .getByRole("dialog")
      .getByLabel("活动名称", { exact: true })
      .fill("界面测试新活动");
    await page
      .getByRole("dialog")
      .getByLabel("城市", { exact: true })
      .fill("南京");
    await page
      .getByRole("dialog")
      .getByLabel("类别", { exact: true })
      .fill("技术");
    await page
      .getByRole("dialog")
      .getByLabel("活动介绍", { exact: true })
      .fill("真实创建、审核与发布");
    await page.getByRole("button", { name: "保存", exact: true }).click();
    const card = page
      .locator("article")
      .filter({ has: page.getByRole("heading", { name: "界面测试新活动" }) });
    await card.getByRole("button", { name: "添加场次" }).click();
    await page.getByRole("dialog").getByLabel("场次名称").fill("测试场次");
    await page.getByRole("button", { name: "保存", exact: true }).click();
    await card.getByRole("button", { name: "添加票种" }).click();
    await page.getByRole("dialog").getByLabel("票种名称").fill("普通席");
    await page.getByRole("button", { name: "保存", exact: true }).click();
    await card.getByRole("button", { name: "提交审核" }).click();
    await card.getByText("待审核", { exact: true }).waitFor();
    record("界面创建草稿、场次、票种并提交审核");
    await login("admin");
    await waitHeading("活动审核");
    await shot("08-review");
    await page
      .locator("article")
      .filter({ has: page.getByRole("heading", { name: "界面测试新活动" }) })
      .getByRole("button", { name: "审核通过" })
      .click();
    await page
      .locator("article")
      .filter({ has: page.getByRole("heading", { name: "界面测试新活动" }) })
      .getByText("已发布", { exact: true })
      .waitFor();
    record("管理员审核发布");
    await page.getByRole("button", { name: "平台汇总", exact: true }).click();
    await waitHeading("平台汇总");
    await shot("09-summary");
    await page.getByRole("button", { name: "操作日志", exact: true }).click();
    await waitHeading("操作日志");
    await page.getByLabel("操作名称").fill("register");
    await page.getByRole("button", { name: "查询日志" }).click();
    await page.locator("td").filter({ hasText: "register" }).first().waitFor();
    await shot("10-logs");
    record("平台汇总和操作日志筛选");
    // Advance only the test fixture clock to the seeded event's start.
    const initialClock = Number(
      fs.readFileSync(path.join(fixture, "clock.txt"), "utf8"),
    );
    fs.writeFileSync(
      path.join(fixture, "clock.txt"),
      String(initialClock + 90001),
    );
    await login("checker");
    await waitHeading("凭证核验");
    await page.getByLabel("凭证码", { exact: true }).fill(credential);
    await page.getByRole("button", { name: "核验签到 →" }).click();
    await page.getByText("本次记入签到数", { exact: true }).waitFor();
    await page.getByRole("button", { name: "核验签到 →" }).click();
    await page.getByText("未重复计数", { exact: true }).waitFor();
    await shot("11-checkin");
    record("授权检票及重复检票不计数");
    await login("other_checker");
    await page.getByLabel("凭证码", { exact: true }).fill(credential);
    await page.getByRole("button", { name: "核验签到 →" }).click();
    await page
      .getByRole("status")
      .filter({ hasText: "未获此场次检票授权" })
      .waitFor();
    record("未授权检票被服务端拒绝");
    await page.setViewportSize({ width: 390, height: 844 });
    await shot("12-mobile-checkin");
    assert.deepEqual(errors, []);
    record("无浏览器脚本异常，窄屏检查");
    fs.writeFileSync(
      path.join(root, "checks", "ui-result.json"),
      JSON.stringify(
        { steps, errors, screenshots: fs.readdirSync(output) },
        null,
        2,
      ),
    );
  } catch (error) {
    await page.screenshot({
      path: path.join(fixture, "failure.png"),
      fullPage: true,
    });
    throw error;
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
