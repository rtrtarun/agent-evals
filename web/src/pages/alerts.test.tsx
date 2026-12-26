import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { EVALUATION_SUMMARY, ME, fakeApi, renderAt } from "../test-api";

const EID = EVALUATION_SUMMARY.evaluation_id;
const RULE = {
  rule_id: "ar_0123456789ab",
  name: "Regressions",
  metric: "regression",
  threshold: null,
  channel: "webhook",
  target: "https://hooks.example.com/...",
  window_minutes: 60,
  muted_until: null,
  created_by: "user:u_ada",
  created_at: "2026-12-26T09:00:00Z",
};
const ALERTS = [
  {
    alert_id: "alert_0123456789ab",
    rule_id: RULE.rule_id,
    rule: "Regressions",
    metric: "regression",
    channel: "webhook",
    subject: "dataset:cases",
    title: "1 regression from v1 to v2",
    link: `/compare?e=${EID}&base=v1&new=v2`,
    detail: {},
    events: 2,
    muted: false,
    opened_at: "2026-12-26T09:01:00Z",
    last_at: "2026-12-26T09:02:00Z",
    delivery: "queued",
    delivery_error: "the webhook answered 500",
  },
  {
    alert_id: "alert_ba9876543210",
    rule_id: "ar_ba9876543210",
    rule: "Dead jobs",
    metric: "dead_letter",
    channel: "email",
    subject: "kind:judge",
    title: "a judge job is dead: the model answered 500",
    link: "/jobs?status=dead&job=j_1",
    detail: {},
    events: 1,
    muted: true,
    opened_at: "2026-12-26T08:00:00Z",
    last_at: "2026-12-26T08:00:00Z",
    delivery: null,
    delivery_error: null,
  },
];
const MUTES = [
  {
    rule_id: "ar_ba9876543210",
    name: "Dead jobs",
    until: "2026-12-26T10:00:00Z",
    reason: "planned outage",
    created_by: "user:u_ada",
    created_at: "2026-12-26T07:59:00Z",
  },
];

describe("S13 alerts (PL18)", () => {
  it("lists recent alerts with links to the screen that explains each, and how sending went", async () => {
    fakeApi({ "/me": ME, "/evaluations": [EVALUATION_SUMMARY], "/alert-rules": [RULE], "/alerts": ALERTS, "/alert-mutes": MUTES });
    renderAt("/alerts");
    const recent = await screen.findByRole("region", { name: "Recent alerts" });
    expect(await within(recent).findByRole("link", { name: "1 regression from v1 to v2" })).toHaveAttribute(
      "href",
      `/compare?e=${EID}&base=v1&new=v2`,
    );
    expect(recent).toHaveTextContent("◐ retrying");
    expect(recent).toHaveTextContent("the webhook answered 500");
    expect(recent).toHaveTextContent("– muted, not sent");
    const rules = screen.getByRole("region", { name: "Rules" });
    expect(await within(rules).findByText("webhook: https://hooks.example.com/...")).toBeInTheDocument();
    expect(within(rules).queryByRole("button", { name: "Mute" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Add rule" })).toBeNull();
    expect(await screen.findByText("planned outage")).toBeInTheDocument();
  });

  it("a maintainer adds a rule and mutes one with a reason (PL18.R1, R3)", async () => {
    const posted: unknown[] = [];
    fakeApi({
      "/me": { ...ME, role: "maintainer", actions: [...ME.actions, "alerts.manage"] },
      "/evaluations": [EVALUATION_SUMMARY],
      "GET /alert-rules": [RULE],
      "POST /alert-rules": async (_url: URL, request: Request) => {
        posted.push(await request.json());
        return { ...RULE, rule_id: "ar_000000000001", metric: "pass_rate", threshold: 0.8 };
      },
      [`/alert-rules/${RULE.rule_id}/mute`]: async (_url: URL, request: Request) => {
        posted.push(await request.json());
        return { ...RULE, muted_until: "2026-12-26T13:00:00Z" };
      },
      "/alerts": [],
      "/alert-mutes": [],
    });
    renderAt("/alerts");
    const user = userEvent.setup();
    await screen.findByRole("button", { name: "Add rule" });
    await user.type(screen.getByLabelText("Name"), "Pass rate");
    await user.selectOptions(screen.getByLabelText("Watch"), "pass_rate");
    await user.clear(screen.getByLabelText("Alert below (%)"));
    await user.type(screen.getByLabelText("Alert below (%)"), "80");
    await user.type(screen.getByLabelText("Email address"), "ops@example.com");
    await user.click(screen.getByRole("button", { name: "Add rule" }));
    expect(posted[0]).toEqual({
      name: "Pass rate",
      metric: "pass_rate",
      channel: "email",
      target: "ops@example.com",
      window_minutes: 60,
      threshold: 0.8,
    });

    const rules = screen.getByRole("region", { name: "Rules" });
    await user.selectOptions(within(rules).getByLabelText("Mute for"), "240");
    await user.type(within(rules).getByLabelText("Reason"), "deploy");
    await user.click(within(rules).getByRole("button", { name: "Mute" }));
    expect(posted[1]).toEqual({ minutes: 240, reason: "deploy" });
    expect(screen.getByText("No alerts yet.")).toBeInTheDocument();
  }, 20000); // many keystrokes

  it("shows a new webhook rule's signing secret once (backlog B2)", async () => {
    fakeApi({
      "/me": { ...ME, role: "maintainer", actions: [...ME.actions, "alerts.manage"] },
      "/evaluations": [EVALUATION_SUMMARY],
      "GET /alert-rules": [RULE],
      "POST /alert-rules": { ...RULE, signing_secret: "whsec_c2VjcmV0" },
      "/alerts": [],
      "/alert-mutes": [],
    });
    renderAt("/alerts");
    const user = userEvent.setup();
    await screen.findByRole("button", { name: "Add rule" });
    await user.type(screen.getByLabelText("Name"), "Hook");
    await user.selectOptions(screen.getByLabelText("Send by"), "webhook");
    await user.type(screen.getByLabelText(/Webhook URL/), "https://hooks.example.com/x");
    await user.click(screen.getByRole("button", { name: "Add rule" }));
    expect(await screen.findByText("whsec_c2VjcmV0")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "I have copied it" }));
    expect(screen.queryByText("whsec_c2VjcmV0")).not.toBeInTheDocument();
  }, 20000);
});
