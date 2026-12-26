import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ME, fakeApi, renderAt } from "../test-api";

const SUMMARY = {
  kind: "online",
  note: "online: the inventory is what the assistant saw",
  window_days: 14,
  days: [{ day: "2026-12-26", scored: 25, passed: 10, borderline: 0, failed: 15, not_gradable: 3, pass_rate: 0.4 }],
  worst_checks: [{ check_id: "C4", failed: 15, partial: 0, applicable: 25 }],
};
const SETTINGS = {
  enabled: false,
  tag: null,
  default_request_type: null,
  cursor: null,
  updated_by: null,
  updated_at: null,
  rate: 0.05,
  daily_cap: 10000,
};

describe("online evaluation (PL22)", () => {
  it("S1 shows online scores apart from offline verdicts, labelled as what the assistant saw", async () => {
    fakeApi({ "/me": ME, "/evaluations": [], "/online/summary": SUMMARY });
    renderAt("/");
    const panel = await screen.findByRole("region", { name: "Online: live traces" });
    expect(await within(panel).findByText(/the inventory is what the assistant saw/)).toBeInTheDocument();
    expect(panel).toHaveTextContent("These are not offline verdicts.");
    const day = within(panel).getByRole("row", { name: /2026-12-26/ });
    expect(day).toHaveTextContent("25");
    expect(day).toHaveTextContent("40%");
    expect(panel).toHaveTextContent("C4 (15 failed, 0 partial of 25)");
  });

  it("says so when no live trace was scored", async () => {
    fakeApi({ "/me": ME, "/evaluations": [], "/online/summary": { ...SUMMARY, days: [], worst_checks: [] } });
    renderAt("/");
    expect(await screen.findByText("No live traces scored in the last 14 days.")).toBeInTheDocument();
  });

  it("an admin turns it on with a tag (D7)", async () => {
    const sent: unknown[] = [];
    fakeApi({
      "/me": { ...ME, role: "admin", actions: [...ME.actions, "online.manage"] },
      "GET /online/settings": SETTINGS,
      "PUT /online/settings": async (_url: URL, request: Request) => {
        sent.push(await request.json());
        return { ...SETTINGS, enabled: true, tag: "prod", updated_by: "user:u_ada", updated_at: "2026-12-26T09:00:00Z" };
      },
    });
    renderAt("/settings");
    const section = await screen.findByRole("region", { name: "Online evaluation" });
    expect(await within(section).findByText(/at most 10000 a UTC day/)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(within(section).getByLabelText("On"));
    await user.type(within(section).getByLabelText("Tag"), "prod");
    await user.click(within(section).getByRole("button", { name: "Save" }));
    expect(sent).toEqual([{ enabled: true, tag: "prod", default_request_type: null }]);
  }, 20000);

  it("an admin sets a default request type for traces without a type tag (backlog B12)", async () => {
    const sent: unknown[] = [];
    fakeApi({
      "/me": { ...ME, role: "admin", actions: [...ME.actions, "online.manage"] },
      "GET /online/settings": { ...SETTINGS, enabled: true, tag: "prod" },
      "PUT /online/settings": async (_url: URL, request: Request) => {
        sent.push(await request.json());
        return { ...SETTINGS, enabled: true, tag: "prod", default_request_type: "read_only" };
      },
    });
    renderAt("/settings");
    const section = await screen.findByRole("region", { name: "Online evaluation" });
    const select = await within(section).findByLabelText("Default request type");
    expect(within(select).queryByRole("option", { name: "cleanup_confirmed" })).toBeNull();
    const user = userEvent.setup();
    await user.selectOptions(select, "read_only");
    await user.click(within(section).getByRole("button", { name: "Save" }));
    expect(sent).toEqual([{ enabled: true, tag: "prod", default_request_type: "read_only" }]);
  }, 20000);

  it("a viewer does not see the setting", async () => {
    fakeApi({ "/me": ME });
    renderAt("/settings");
    await screen.findByRole("heading", { name: "Settings" });
    expect(screen.queryByRole("region", { name: "Online evaluation" })).toBeNull();
  });
});
