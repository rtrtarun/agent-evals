import { render, screen } from "@testing-library/react";
import { CheckStatus, JudgeBadge, Label, Severity, Verdict } from "./Badges";
import { RecordedText } from "./States";

describe("visual rules (platform-spec 11.5, PL23.R3)", () => {
  it.each([
    ["PASS", "✓"],
    ["BORDERLINE", "◐"],
    ["FAIL", "✗"],
  ] as const)("a %s verdict shows its icon and its word", (value, icon) => {
    const { container } = render(<Verdict value={value} />);
    expect(container).toHaveTextContent(`${icon} ${value}`);
    expect(screen.getByText(icon, { exact: false })).toHaveAttribute("aria-hidden", "true");
  });

  it("a missing verdict says so", () => {
    render(<Verdict value={null} />);
    expect(screen.getByText("no verdict")).toBeInTheDocument();
  });

  it.each([
    ["PASS", "✓ pass"],
    ["PARTIAL", "◐ partial"],
    ["FAIL", "✗ fail"],
    ["NOT_APPLICABLE", "– not applicable"],
  ] as const)("check status %s is a word, not only a colour", (value, text) => {
    const { container } = render(<CheckStatus value={value} />);
    expect(container).toHaveTextContent(text);
  });

  it("severity is a word", () => {
    render(<Severity value="critical" />);
    expect(screen.getByText("critical")).toBeInTheDocument();
  });

  it("the judge always says advisory (PL23.R5)", () => {
    const { container, rerender } = render(<JudgeBadge score={0.7} />);
    expect(container).toHaveTextContent("Judge (advisory): 0.70");
    rerender(<JudgeBadge />);
    expect(container).toHaveTextContent("Judge (advisory)");
  });

  it("a label mismatch is spelled out", () => {
    const { container, rerender } = render(<Label value="good" mismatch />);
    expect(container).toHaveTextContent("good ≠ label mismatch");
    rerender(<Label value="good" mismatch={false} />);
    expect(container).toHaveTextContent("good (matches)");
    rerender(<Label value={null} mismatch={false} />);
    expect(container).toHaveTextContent("unlabelled");
  });
});

describe("recorded text is untrusted (PL23.R2)", () => {
  it("shows markup as text and creates no elements from it", () => {
    const hostile = '<script>window.pwned = 1</script><img src=x onerror="window.pwned = 2"> **bold**';
    const { container } = render(<RecordedText text={hostile} label="Response" />);
    expect(screen.getByLabelText("Response")).toHaveTextContent(hostile);
    expect(container.querySelector("script, img")).toBeNull();
    expect(container.querySelector("strong, b")).toBeNull();
  });
});
